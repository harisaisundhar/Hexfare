"""Focused causal-reduction and bounded-capture regressions."""

import json
import subprocess
import sys

import pytest

from hexfare.core.dispatch import Dispatcher
from hexfare.core.events import Ping, Register
from hexfare.core.model import Config
from hexfare.sim.artifacts import captured_execution, load_bundle, replay_bundle, save_bundle
from hexfare.sim.minimize import minimize
from hexfare.sim.recipe import directed, evaluate
from hexfare.sim.trace import TraceTape, canonical
from hexfare.sim.world import (
    CapturedFailure,
    IncompleteCapture,
    Recorder,
    Scenario,
    replay,
    scenario_recipe,
    simulate,
)


@pytest.mark.parametrize("policy", ["greedy", "batch"])
def test_synthetic_failure_reduction_regenerates_consequences(tmp_path, policy):
    recipe = scenario_recipe(
        Scenario(
            drivers=6,
            riders=8,
            duration_us=1_000_000,
            offer_loss=0,
            decline_rate=0,
            duplicate_rate=1,
            offer_delay_us=500_000,
            timer_delay_us=1,
        ),
        Config(policy=policy, radius_m=10_000, lease_us=500_000),
        mutation_id="expired_accept",
    )
    execution = evaluate(recipe)
    assert execution["outcome"] == "FAILURE"
    original = save_bundle(tmp_path / "original", execution, recipe)
    result = minimize(original, tmp_path / "reduced", max_seconds=30)
    assert result["one_minimal"] and result["control_clean"]
    assert set(result["retained_groups"]) == set(execution["failure"]["subject_roots"].values())
    assert replay_bundle(result["bundle"])["verified"]
    _, data = load_bundle(result["bundle"])
    reduced = data["recipe.json"]
    assert reduced["scenario"] == recipe["scenario"]  # Never shorten the horizon or renumber roots.
    assert reduced["config"] == recipe["config"]
    assert evaluate(reduced, control=True)["outcome"] == "CLEAN"


def test_mask_preserves_root_draws_but_regenerates_generated_ids():
    recipe = scenario_recipe(
        Scenario(
            drivers=8,
            riders=10,
            duration_us=3_000_000,
            offer_loss=0,
            decline_rate=0,
            movement="static",
        ),
        Config(radius_m=10_000),
    )
    original = evaluate(recipe)
    first_ride = next(
        row["event"]["data"]["request_id"]
        for row in original["tape"]
        if row.get("event", {}).get("type") == "Ride"
    )
    reduced = evaluate(
        {**recipe, "enabled_groups": [g for g in recipe["enabled_groups"] if g != first_ride]}
    )
    assert replay(reduced)["verified"]

    def roots(result):
        return [
            (r["at_us"], r["event"])
            for r in result["tape"]
            if r["event"]["type"] in {"Register", "Ride", "Ping"}
            and r["event"]["data"].get("request_id") != first_ride
            # Busy-driver heartbeats during drain are regenerated descendants.
            and r["at_us"] <= recipe["scenario"]["duration_us"]
        ]

    assert roots(original) == roots(reduced)

    def holds(result):
        return {
            e["data"]["data"]["request_id"]: e["data"]["data"]["hold_id"]
            for row in result["tape"]
            for e in row["effects"]
            if e["type"] == "Send" and e["data"]["kind"] == "Offer"
        }

    before, after = holds(original), holds(reduced)
    assert any(before[r] != after[r] for r in before.keys() & after.keys())


def test_spill_budget_replay_and_incomplete_record(tmp_path):
    tape = TraceTape()
    encoded = canonical({"padding": "x" * 4096})
    try:
        for _ in range(300):
            tape.append_encoded(encoded)
        assert tape.bytes_written > 1024 * 1024
        assert tape._stream._rolled  # Verify the actual spill, not just an event count.
        assert tape[-1] == {"padding": "x" * 4096}
        assert sum(len(row) for row in tape.iter_encoded()) == tape.bytes_written
    finally:
        tape.close()
    recorder = Recorder(Dispatcher(), trace_limits={"max_bytes": 4096, "max_record_bytes": 1024})
    try:
        recorder.apply(Register("d", 40.75, -73.98), 0)
        with pytest.raises(CapturedFailure) as failure:
            for seq in range(100):
                recorder.apply(Ping("d", 1, seq, 40.75, -73.98), seq + 1)
        assert recorder.failure["check_id"] == "TRACE_BUDGET"
        assert replay_bundle(save_bundle(tmp_path / "budget", captured_execution(failure.value)))[
            "verified"
        ]
    finally:
        recorder.tape.close()
    recorder = Recorder(Dispatcher(), trace_limits={"max_bytes": 4096, "max_record_bytes": 1024})
    try:
        with pytest.raises(IncompleteCapture) as failure:
            recorder.apply(Register("x" * 1500, 40.75, -73.98), 0)
        bundle = save_bundle(tmp_path / "oversized", captured_execution(failure.value))
        assert json.loads((bundle / "manifest.json").read_text())["complete"] is False
        assert (bundle / "capture_error.json").exists()
        with pytest.raises(ValueError, match="incomplete"):
            replay_bundle(bundle)
    finally:
        recorder.tape.close()


def test_solver_exception_is_captured_and_replayed(tmp_path, monkeypatch):
    def broken_solver(effect):
        raise RuntimeError("deliberate solver exception")

    monkeypatch.setattr("hexfare.sim.world.solve", broken_solver)
    with pytest.raises(CapturedFailure) as failure:
        simulate(
            Scenario(drivers=4, riders=2, duration_us=1_000_000),
            Config(policy="batch", radius_m=10_000),
        )
    execution = captured_execution(failure.value)
    try:
        assert execution["failure"]["phase"] == "solver"
        assert execution["recipe"]["kind"] == "synthetic"
        assert replay_bundle(save_bundle(tmp_path / "solver", execution))["verified"]
    finally:
        execution["tape"].close()


@pytest.mark.parametrize("mode", ["timeout", "interrupt"])
def test_supervised_trial_preserves_best_on_stop(tmp_path, monkeypatch, mode):
    recipe = directed("expired_accept", padding=2)
    original = save_bundle(tmp_path / "original", evaluate(recipe), recipe)
    real_run, calls = subprocess.run, 0

    def stopped_trial(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 4:
            if mode == "interrupt":
                raise KeyboardInterrupt
            # Exercise subprocess.run's actual kill/wait path, not a fake timeout.
            return real_run(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                timeout=0.05,
                capture_output=True,
                text=True,
            )
        return real_run(*args, **kwargs)

    monkeypatch.setattr("hexfare.sim.minimize.subprocess.run", stopped_trial)
    result = minimize(original, tmp_path / "stopped", max_runs=4)
    assert result["status"] == ("interrupted" if mode == "interrupt" else "budget_exhausted")
    assert not result["one_minimal"]
    assert result["retained_groups"] == recipe["enabled_groups"]
    assert replay_bundle(result["bundle"])["verified"]
    if mode == "timeout":
        assert result["attempts"][-1]["reason"] == "worker timeout"
