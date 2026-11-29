import json

import pytest

from hexfare.core.dispatch import Dispatcher
from hexfare.core.events import Register, Ride
from hexfare.sim.artifacts import captured_execution, load_bundle, replay_bundle, save_bundle
from hexfare.sim.minimize import minimize
from hexfare.sim.recipe import directed, evaluate
from hexfare.sim.world import CapturedFailure, Recorder


@pytest.mark.parametrize("case", ["expired_accept", "stale_session"])
def test_reduce_and_replay_directed_failure(tmp_path, case):
    recipe = directed(case, padding=3)
    execution = evaluate(recipe)
    original = save_bundle(tmp_path / "original", execution, recipe)
    assert replay_bundle(original)["verified"]
    result = minimize(original, tmp_path / "reduced", max_seconds=20)
    assert result["one_minimal"] and result["control_clean"]
    assert result["retained_groups"] == ["target"]
    assert replay_bundle(result["bundle"])["events"] == 3
    manifest, data = load_bundle(original)
    assert len(data["trace.jsonl"]) == 9
    trace = original / "trace.jsonl"
    trace.write_bytes(trace.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="checksum"):
        replay_bundle(original)


def test_capture_step_exception_and_finalize(tmp_path):
    recorder = Recorder(Dispatcher())
    with pytest.raises(CapturedFailure) as failure:
        recorder.apply(Register("d", 91, 0), 0)
    execution = captured_execution(failure.value)
    assert execution["tape"][-1]["effects"] is None
    assert execution["failure"]["phase"] == "step"
    assert replay_bundle(save_bundle(tmp_path / "exception", execution))["verified"]
    recorder = Recorder(Dispatcher())
    recorder.apply(Register("d", 40.75, -73.98), 0)
    recorder.apply(Ride("r", "r", 40.75, -73.98), 1)
    with pytest.raises(CapturedFailure) as failure:
        recorder.finalize()
    execution = captured_execution(failure.value)
    assert execution["failure"]["phase"] == "finalize"
    assert replay_bundle(save_bundle(tmp_path / "finalize", execution))["verified"]


def test_budget_does_not_claim_minimality(tmp_path):
    recipe = directed("expired_accept")
    original = save_bundle(tmp_path / "original", evaluate(recipe), recipe)
    result = minimize(original, tmp_path / "limited", max_runs=3)
    assert result["status"] == "budget_exhausted"
    assert not result["one_minimal"]
    assert replay_bundle(result["bundle"])["verified"]
    manifest = original / "manifest.json"
    data = json.loads(manifest.read_text())
    data["schema_version"] = 999
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="unsupported"):
        load_bundle(original)
