"""A few complete workflows, rather than a large matrix of implementation assertions."""

import csv
import json
from datetime import datetime, timedelta

import pytest

from hexfare.core.model import Config
from hexfare.data.trips import local_time, normalize, validate_workload
from hexfare.provenance import provenance
from hexfare.sim.artifacts import ensure_compatible, replay_bundle, save_bundle
from hexfare.sim.minimize import minimize
from hexfare.sim.motion import Journey
from hexfare.sim.recipe import evaluate
from hexfare.sim.runs import load_run, replay_run, save_run
from hexfare.sim.world import historical_recipe, keyed, run_scenario
from hexfare.studies import research
from hexfare.telemetry import Histogram


def source(tmp_path):
    # Hand-authored test input, not a redistributed real trip.
    lat = 40.755 + (keyed(42, "d00000", "lat") - 0.5) * 0.055
    lon = -73.985 + (keyed(42, "d00000", "lon") - 0.5) * 0.035
    path = tmp_path / "input.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "pickup_datetime",
                "dropoff_datetime",
                "pickup_latitude",
                "pickup_longitude",
                "dropoff_latitude",
                "dropoff_longitude",
                "trip_distance",
            ]
        )
        for second in (5, 30):
            start = datetime(2015, 1, 23, 18, 0, second)
            writer.writerow(
                [
                    start.isoformat(),
                    (start + timedelta(seconds=20)).isoformat(),
                    lat + 0.001,
                    lon,
                    lat + 0.002,
                    lon + 0.001,
                    0.3,
                ]
            )
        writer.writerow(["2015-01-23T18:00:40", "2015-01-23T18:01:00", 0, 0, 0, 0, 1])
    return path


def test_import_time_quality_and_content_identity(tmp_path):
    workload = normalize(source(tmp_path), start="2015-01-23T18:00:00", seconds=60, limit=1)
    assert workload["counts"] == {
        "rows_scanned": 3,
        "valid_in_window": 2,
        "invalid_trip": 1,
        "omitted_by_limit": 1,
        "retained": 1,
    }
    assert workload["start_utc"] == "2015-01-23T23:00:00+00:00"
    assert workload["trips"][0]["at_us"] == 5_000_000
    assert local_time("2015-11-01T01:30:00-04:00") != local_time("2015-11-01T01:30:00-05:00")
    for value in ("2015-11-01T01:30:00", "2015-03-08T02:30:00"):
        with pytest.raises(ValueError, match="ambiguous or nonexistent"):
            local_time(value)
    workload["trips"][0]["at_us"] += 1
    with pytest.raises(ValueError, match="checksum"):
        validate_workload(workload)


def test_movement_release_streaming_replay_and_corruption(tmp_path):
    workload = normalize(source(tmp_path), start="2015-01-23T18:00:00", seconds=60, limit=1)
    recipe = historical_recipe(workload, drivers=1, config=Config(speed_mps=8))
    recipe["scenario"] = {**recipe["scenario"], "offer_loss": 0, "decline_rate": 0}
    result = run_scenario(recipe, capture_frames=True)
    try:
        assert result["metrics"]["completed"] == 1
        driver = result["final_state"]["drivers"][0]
        trip = workload["trips"][0]
        assert driver["assignment_id"] is None
        assert (driver["lat"], driver["lon"]) == (trip["dropoff_lat"], trip["dropoff_lon"])
        phases = {j["phase"] for frame in result["frames"] for j in frame["journeys"]}
        assert phases == {"pickup", "occupied"}
        assert any(frame["cells"] for frame in result["frames"])
        run = save_run(tmp_path / "run", result)
        assert replay_run(run)["verified"]
        _, loaded = load_run(run, viewer=True)
        assert loaded["metrics"]["demand"] == sum(loaded["metrics"]["outcomes"].values())
        trace = run / "trace.jsonl"
        with trace.open("ab") as stream:
            stream.write(b"\n")
        with pytest.raises(ValueError, match="checksum"):
            replay_run(run)
    finally:
        result["tape"].close()
    journey = Journey("a", "r", "d", 0, 10, 30, 40, -74, 42, -74, 44, -72)
    assert journey.position(5) == (41, -74)
    assert journey.position(20) == (43, -73)


def test_historical_failure_recipe_reduces_without_changing_dataset(tmp_path):
    workload = normalize(source(tmp_path), start="2015-01-23T18:00:00", seconds=60)
    recipe = historical_recipe(
        workload, drivers=2, config=Config(radius_m=20_000, lease_us=500_000)
    )
    recipe["mutation_id"] = "expired_accept"
    recipe["scenario"] = {
        **recipe["scenario"],
        "offer_loss": 0,
        "decline_rate": 0,
        "offer_delay_us": 500_000,
        "timer_delay_us": 1,
    }
    execution = evaluate(recipe)
    bundle = save_bundle(tmp_path / "original", execution, recipe)
    result = minimize(bundle, tmp_path / "reduced", max_seconds=20)
    assert result["one_minimal"] and result["control_clean"]
    assert len(result["retained_groups"]) == 2
    assert replay_bundle(result["bundle"])["verified"]
    from hexfare.sim.artifacts import load_bundle

    _, data = load_bundle(result["bundle"])
    assert data["recipe.json"]["workload"] == workload


def test_paired_study_accounts_for_every_request(tmp_path):
    report = research(tmp_path / "study", seeds=1, drivers=2, riders=16, seconds=15)
    assert report["status"] == "complete" and report["completed_runs"] == 4
    assert len({r["workload_hash"] for r in report["runs"]}) == 1
    assert (tmp_path / "study/report.csv").exists()
    for run in report["runs"]:
        assert run["verified"]
        assert run["metrics"]["demand"] == 16 == sum(run["metrics"]["outcomes"].values())
        assert 0 <= run["metrics"]["busy_fraction_in_arrival_window"] <= 1
    assert all(
        c["exploratory_paired_bootstrap_95_percent_interval"] is None for c in report["comparisons"]
    )
    assert any(r["metrics"]["outcomes"].get("price_balked", 0) for r in report["runs"])


def test_scoped_compatibility_and_cumulative_telemetry():
    environment = {**provenance(), "source_hash": "different presentation source"}
    ensure_compatible({"environment": environment, "config": {}})
    environment["execution_hash"] = "different dispatch semantics"
    with pytest.raises(ValueError, match="source differs"):
        ensure_compatible({"environment": environment, "config": {}})
    histogram = Histogram(bounds=(0.001, 0.01))
    for value in (0.0005, 0.001, 0.02):
        histogram.observe(value)
    assert histogram.buckets == [2, 2]
    assert 'latency_bucket{le="+Inf"} 3' in histogram.prometheus("latency")


def test_study_timeout_is_a_partial_receipt(tmp_path):
    report = research(
        tmp_path / "timeout",
        seeds=1,
        drivers=1,
        riders=1,
        seconds=1,
        policies=("greedy",),
        run_seconds=0.001,
    )
    assert report["status"] == "incomplete" and report["completed_runs"] == 0
    assert report["runs"][0]["status"] == "timeout"
    saved = json.loads((tmp_path / "timeout/report.json").read_text())
    assert saved["status"] == "incomplete"
