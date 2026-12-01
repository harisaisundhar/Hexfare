"""Focused application contracts: real evidence, lifecycle, and import boundaries."""

import base64
import hashlib
import io
import json
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from hexfare.lab.evidence import Evidence, extract_archive, index_evidence, query_index
from hexfare.lab.service import Lab
from hexfare.provenance import provenance


def wait(lab, identity, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = lab.get_job(identity)
        if job["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return job
        time.sleep(0.025)
    raise AssertionError("application worker did not finish within its deadline")


@pytest.fixture
def lab(tmp_path):
    service = Lab(tmp_path / "workspace")
    try:
        yield service
    finally:
        service.close()


def test_failure_journey_preserves_control_and_portable_recipe(lab):
    created = lab.create_run({"preset": "expired_accept", "padding": 1})
    assert wait(lab, created["job_id"])["status"] == "succeeded"
    run = lab.get_run(created["run_id"])
    assert run["status"] == "ready"
    assert run["failure"]["check_id"] == "LIVE_HOLD_REQUIRED"
    assert run["verification"]["status"] == "verified"
    assert run["children"][0]["relation"] == "healthy_control"
    requests = lab.requests(run["id"])
    assert any(item["request_id"] == "r" for item in requests["items"])
    events = lab.events(run["id"], request_id="r")
    assert events["items"][-1]["failure"]["check_id"] == "LIVE_HOLD_REQUIRED"
    state = lab.state(run["id"], run["failure_event"])
    assert state["status"] == "queued"
    assert wait(lab, state["job_id"])["status"] == "succeeded"
    state = lab.state(run["id"], run["failure_event"])
    assert state["status"] == "ready"
    assert state["before"]["holds"]
    assert state["after"]["assignments"]
    assert state["before"]["scope"] == "event participants"
    exported = lab.export(run["id"])
    imported = lab.import_upload(
        {"name": "evidence.zip", "data_base64": base64.b64encode(exported).decode()}
    )
    assert wait(lab, imported["job_id"])["status"] == "succeeded"
    copy = lab.get_run(imported["run_id"])
    assert copy["origin_id"] == run["id"]
    assert copy["capabilities"]["rerun"]
    assert copy["verification"]["status"] == "not_verified"
    assert copy["children"][0]["relation"] == "healthy_control"
    assert copy["children"][0]["verification"]["status"] == "not_verified"
    verified = lab.action(copy["id"], "verify")
    assert wait(lab, verified["job_id"])["status"] == "succeeded"
    assert lab.get_run(copy["id"])["verification"]["status"] == "verified"


def test_study_resume_reuses_verified_completed_arms(lab):
    created = lab.create_study(
        {"policies": ["greedy"], "seeds": 1, "drivers": 3, "riders": 8, "seconds": 5}
    )
    assert wait(lab, created["job_id"])["status"] == "succeeded"
    run = lab.get_run(created["run_id"])
    assert run["report"]["completed_runs"] == 2
    files = {path: path.read_bytes() for path in Path(run["artifact_path"]).rglob("manifest.json")}
    # Resume performs compatibility and evidence verification, with no extra arm attempts.
    resumed = lab.job_action(created["job_id"], "resume")
    assert wait(lab, resumed["job_id"])["status"] == "succeeded"
    assert {path: path.read_bytes() for path in files} == files
    assert lab.get_run(created["run_id"])["report"]["completed_runs"] == 2


@pytest.mark.parametrize(
    "invalid_cache", ["missing", "malformed", "legacy_inline", "cancelled", "failed"]
)
def test_disposable_event_state_recovers_without_resetting_workspace(lab, invalid_cache):
    created = lab.create_run({"preset": "baseline", "drivers": 2, "riders": 3, "seconds": 1})
    assert wait(lab, created["job_id"])["status"] == "succeeded"
    first = lab.state(created["run_id"], 0)
    job = wait(lab, first["job_id"])
    assert job["status"] == "succeeded"
    cache = Path(job["result"]["state_file"])
    if invalid_cache == "missing":
        cache.unlink()
    elif invalid_cache == "malformed":
        cache.write_text("[]")
    elif invalid_cache == "legacy_inline":
        job["result"] = {"status": "ready", "before": {}, "after": {}}
        lab._put("jobs", job)
    else:
        job["status"] = invalid_cache
        job["error"] = "Transient worker interruption"
        job["result"] = {"error": job["error"], "type": "OSError"}
        lab._put("jobs", job)
    rebuilt = lab.state(created["run_id"], 0)
    assert rebuilt["status"] == "queued"
    assert rebuilt["job_id"] != first["job_id"]
    assert lab.get_job(first["job_id"])["result"]["evicted"]
    assert wait(lab, rebuilt["job_id"])["status"] == "succeeded"
    assert lab.state(created["run_id"], 0)["status"] == "ready"
    assert lab.get_run(created["run_id"])["status"] == "ready"


def test_interrupted_study_resume_preserves_finished_evidence(lab):
    created = lab.create_study(
        {"policies": ["greedy"], "seeds": 5, "drivers": 10, "riders": 30, "seconds": 5}
    )
    deadline = time.monotonic() + 20
    completed = []
    while time.monotonic() < deadline:
        run = lab.get_run(created["run_id"])
        completed = [
            arm for arm in run.get("report", {}).get("runs", []) if arm["status"] == "complete"
        ]
        if completed and lab.get_job(created["job_id"])["status"] == "running":
            break
        time.sleep(0.01)
    assert completed
    root = lab.workspace / "runs" / created["run_id"] / "study"
    manifests = {
        root / arm["path"] / "manifest.json": (root / arm["path"] / "manifest.json").read_bytes()
        for arm in completed
    }
    lab.job_action(created["job_id"], "cancel")
    assert wait(lab, created["job_id"])["status"] == "cancelled"
    resumed = lab.job_action(created["job_id"], "resume")
    job = wait(lab, resumed["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    assert lab.get_run(created["run_id"])["report"]["completed_runs"] == 10
    assert {path: path.read_bytes() for path in manifests} == manifests


def test_idempotency_archive_and_workspace_lock(lab):
    body = {"preset": "baseline", "drivers": 2, "riders": 3, "seconds": 1}
    first = lab.operation("launch-once", "runs", body, lambda: lab.create_run(body))
    second = lab.operation("launch-once", "runs", body, lambda: pytest.fail("duplicate launched"))
    assert first == second
    with pytest.raises(ValueError, match="different request"):
        lab.operation("launch-once", "runs", {"drivers": 4}, lambda: None)
    with pytest.raises(ValueError, match="already open"):
        Lab(lab.workspace)
    assert wait(lab, first["job_id"])["status"] == "succeeded"
    lab.action(first["run_id"], "archive")
    assert not lab.list_runs()
    assert lab.list_runs(archived=True)[0]["id"] == first["run_id"]


def test_reopened_workspace_refreshes_compatibility_and_preserves_verification(lab, monkeypatch):
    created = lab.create_run({"preset": "baseline", "drivers": 2, "riders": 3, "seconds": 1})
    assert wait(lab, created["job_id"])["status"] == "succeeded"
    original = lab.get_run(created["run_id"])
    assert original["verification"]["status"] == "verified"
    lab.close()
    upgraded = provenance()
    upgraded["python"] = "0.0.0"
    monkeypatch.setattr("hexfare.lab.service.provenance", lambda: upgraded)
    reopened = Lab(lab.workspace)
    try:
        run = reopened.get_run(created["run_id"])
        assert run["compatibility"]["actual"]["python"] == "0.0.0"
        assert run["compatibility"]["compatible"] is False
        assert not run["capabilities"]["verify"]
        assert not run["capabilities"]["state"]
        assert not run["capabilities"]["reduce"]
        assert run["verification"] == original["verification"]
        assert reopened.events(created["run_id"])["total"] > 0
    finally:
        reopened.close()


def test_cancel_before_execution_finishes_run_lifecycle(lab):
    with lab.lock:
        created = lab.create_run({"preset": "baseline", "drivers": 2, "riders": 3, "seconds": 1})
        lab.job_action(created["job_id"], "cancel")
    assert lab.get_job(created["job_id"])["status"] == "cancelled"
    assert lab.get_run(created["run_id"])["status"] == "cancelled"


def test_index_order_is_creation_time_and_not_lexical_tail(tmp_path):
    requests = [
        {"request_id": f"z-{index:04}", "created_us": index, "status": "committed"}
        for index in range(600)
    ]
    requests.append({"request_id": "a-new", "created_us": 1000, "status": "committed"})
    path = tmp_path / "legacy.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "config": {},
                "environment": provenance(),
                "tape": [],
                "trace_hash": "0" * 64,
                "final_state": {"requests": requests},
            }
        )
    )
    index = tmp_path / "index.sqlite3"
    index_evidence(path, index)
    result = query_index(index, "requests", limit=10)
    assert result["total"] == 601
    assert result["items"][0]["request_id"] == "a-new"


def test_archive_rejects_traversal_and_undeclared_evidence(tmp_path):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("../escaped.json", "{}")
    with pytest.raises(ValueError, match="unsafe"):
        extract_archive(stream.getvalue(), tmp_path / "bad")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("export.json", json.dumps({"entry": "../../outside", "files": {}}))
    with pytest.raises(ValueError, match="entry"):
        extract_archive(stream.getvalue(), tmp_path / "bad-entry")


def test_incompatible_evidence_remains_inspectable_without_false_verification(lab):
    created = lab.create_run({"preset": "baseline", "drivers": 2, "riders": 3, "seconds": 1})
    assert wait(lab, created["job_id"])["status"] == "succeeded"
    run = lab.get_run(created["run_id"])
    assert run["event_count"] > 0
    original = Evidence(run["artifact_path"])
    assert original.compatibility["compatible"]
    assert original.metadata()["capabilities"]["verify"]
    source = Path(run["artifact_path"])
    summary = json.loads((source / "summary.json").read_text())
    summary["environment"]["execution_hash"] = "0" * 64
    content = json.dumps(summary, sort_keys=True, separators=(",", ":")).encode()
    (source / "summary.json").write_bytes(content)
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["environment"]["execution_hash"] = "0" * 64
    manifest["files"]["summary.json"] = {
        "sha256": hashlib.sha256(content).hexdigest(),
        "bytes": len(content),
    }
    (source / "manifest.json").write_text(json.dumps(manifest))
    imported = lab.import_path(source)
    assert wait(lab, imported["job_id"])["status"] == "succeeded"
    incompatible = lab.get_run(imported["run_id"])
    assert incompatible["integrity"]["status"] == "valid"
    assert incompatible["compatibility"]["compatible"] is False
    assert incompatible["verification"]["status"] == "not_verified"
    assert incompatible["capabilities"]["verify"] is False
    assert incompatible["capabilities"]["state"] is False
    assert lab.events(incompatible["id"])["total"] > 0
    assert lab.requests(incompatible["id"])["total"] > 0
    assert lab.state(incompatible["id"], 0)["status"] == "unavailable"
    with pytest.raises(ValueError, match="cannot verify"):
        lab.action(incompatible["id"], "verify")


def test_prepare_local_csv_and_run_historical(lab):
    source = Path(__file__).parents[1] / "examples" / "trips.csv"
    prepared = lab.prepare(
        {
            "kind": "import-tlc",
            "name": "trips.csv",
            "data_base64": base64.b64encode(source.read_bytes()).decode(),
            "start": "2015-01-23T18:00:00-05:00",
            "seconds": 600,
            "limit": 100,
        }
    )
    job = wait(lab, prepared["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    asset = lab.get_run(prepared["asset_id"])
    assert asset["kind"] == "dataset"
    created = lab.create_run({"preset": "historical", "dataset_id": asset["id"], "drivers": 3})
    job = wait(lab, created["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    assert lab.get_run(created["run_id"])["verification"]["status"] == "verified"
    historical = lab.create_study(
        {
            "dataset_id": asset["id"],
            "policies": ["greedy"],
            "seeds": 1,
            "drivers": 3,
            "riders": 80,
            "seconds": 5,
        }
    )
    job = wait(lab, historical["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    report = lab.get_run(historical["run_id"])["report"]
    assert report["datasets"][0]["dataset_hash"] == asset["summary"]["dataset_hash"]
    assert report["aggregates"]["greedy"]["potential_demand"] == 6


def prepared_road_inputs(lab):
    examples = Path(__file__).parents[1] / "examples"
    assets = {}
    for kind, filename in (("import-tlc", "road-trips.csv"), ("import-roads", "roads.osm")):
        created = lab.prepare(
            {
                "kind": kind,
                "name": filename,
                "data_base64": base64.b64encode((examples / filename).read_bytes()).decode(),
                "start": "2015-01-23T18:00:00",
                "seconds": 600,
                "limit": 100,
            }
        )
        job = wait(lab, created["job_id"])
        assert job["status"] == "succeeded", job.get("error")
        assets["dataset_id" if kind == "import-tlc" else "road_graph_id"] = created["asset_id"]
    created = lab.prepare({"kind": "calibrate-travel", **assets})
    job = wait(lab, created["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    assets["travel_profile_id"] = created["asset_id"]
    return assets


def test_calibration_export_import_preserves_type_and_hash(lab):
    assets = prepared_road_inputs(lab)
    calibrated = lab.get_run(assets["travel_profile_id"])
    assert calibrated["kind"] == "calibration"
    imported = lab.import_upload(
        {
            "name": "calibration.zip",
            "data_base64": base64.b64encode(lab.export(calibrated["id"])).decode(),
        }
    )
    job = wait(lab, imported["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    copy = lab.get_run(imported["run_id"])
    assert copy["kind"] == "calibration"
    assert copy["summary"]["calibration_hash"] == calibrated["summary"]["calibration_hash"]


def test_rerun_omission_preserves_inputs_and_explicit_clear_removes_frozen_inputs(lab):
    assets = prepared_road_inputs(lab)
    created = lab.create_run({"preset": "baseline", "drivers": 2, **assets})
    job = wait(lab, created["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    original = lab.get_run(created["run_id"])
    original_recipe = json.loads(
        (lab.workspace / "runs" / original["id"] / "recipe.json").read_text()
    )
    kept = lab.action(original["id"], "rerun", {"overrides": {"seed": 43}})
    job = wait(lab, kept["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    kept_recipe = json.loads((lab.workspace / "runs" / kept["run_id"] / "recipe.json").read_text())
    assert kept_recipe["kind"] == "historical"
    assert kept_recipe["workload"]["dataset_hash"] == original_recipe["workload"]["dataset_hash"]
    assert kept_recipe["config"]["routing_hash"] == original_recipe["config"]["routing_hash"]
    cleared = lab.action(
        original["id"],
        "rerun",
        {
            "overrides": {
                "preset": "baseline",
                "dataset_id": None,
                "road_graph_id": None,
                "travel_profile_id": None,
                "slowdown": None,
                "occupied_time": None,
                "drivers": 2,
                "riders": 3,
                "seconds": 1,
            }
        },
    )
    job = wait(lab, cleared["job_id"])
    assert job["status"] == "succeeded", job.get("error")
    copy = lab.get_run(cleared["run_id"])
    recipe = json.loads((lab.workspace / "runs" / copy["id"] / "recipe.json").read_text())
    assert recipe["kind"] == "synthetic" and recipe["config"]["routing_hash"] is None
    assert copy["summary"]["metrics"]["demand"] == 3
    assert not any(
        copy["spec"].get(k)
        for k in ("dataset_path", "dataset_paths", "road_graph_path", "travel_profile_path")
    )
    assert (
        json.loads((lab.workspace / "runs" / original["id"] / "recipe.json").read_text())
        == original_recipe
    )


def test_source_receipt_uses_package_checkout_not_callers_repository(tmp_path, monkeypatch):
    from hexfare.lab import worker

    checkout = Path(__file__).resolve().parents[1]
    expected = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    foreign = tmp_path / "other-project"
    subprocess.run(["git", "init", "-q", str(foreign)], check=True)
    monkeypatch.chdir(foreign)
    assert worker.source_receipt()["revision"] == expected
    installed = foreign / "environment" / "site-packages" / "hexfare" / "lab" / "worker.py"
    monkeypatch.setattr(worker, "__file__", str(installed))
    receipt = worker.source_receipt()
    assert receipt["revision"] is None and receipt["dirty"] is None
