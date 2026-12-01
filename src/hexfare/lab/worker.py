"""Supervised application operations. Requests are managed files, never executable recipes."""

import hashlib
import signal
import subprocess
import sys
import time
from pathlib import Path

from hexfare.core.model import Config
from hexfare.lab.evidence import (
    Evidence,
    extract_archive,
    index_evidence,
    inspect_state,
    read_json,
)
from hexfare.provenance import provenance
from hexfare.sim.artifacts import captured_execution, save_bundle
from hexfare.sim.recipe import directed, evaluate, validate
from hexfare.sim.runs import replay_run, run_to_directory
from hexfare.sim.trace import canonical, encoded_rows
from hexfare.sim.world import CapturedFailure, IncompleteCapture, Scenario, scenario_recipe
from hexfare.storage import write_json

PRESETS = [
    {
        "id": "baseline",
        "title": "Baseline city",
        "description": "A recorded synthetic city.",
        "defaults": {"seed": 42, "drivers": 20, "riders": 30, "seconds": 10, "policy": "greedy"},
    },
    {
        "id": "expired_accept",
        "title": "Expired offer acceptance",
        "description": (
            "Planted implementation bug: accepting an expired offer, paired with a healthy control."
        ),
    },
    {
        "id": "stale_session",
        "title": "Replaced driver session",
        "description": (
            "Planted implementation bug: an old driver session changes state, "
            "paired with a healthy control."
        ),
    },
]


def compile_recipe(spec):
    if "recipe" in spec:
        recipe = spec["recipe"]
        validate(recipe)
        return recipe
    preset = spec.get("preset", "baseline")
    if preset in {"expired_accept", "stale_session"}:
        return directed(preset, padding=int(spec.get("padding", 6)))
    if preset not in {"baseline", "historical"}:
        raise ValueError("unknown scenario preset")
    advanced = spec.get("advanced") or {}
    config_keys = {
        "radius_m",
        "speed_mps",
        "lease_us",
        "freshness_us",
        "max_requests",
        "batch_window_us",
        "batch_limit",
        "candidate_limit",
    }
    config = Config(
        policy=spec.get("policy", "greedy"),
        **{k: v for k, v in advanced.items() if k in config_keys},
    )
    if preset == "historical" or spec.get("dataset_path"):
        from hexfare.data.trips import load_workload
        from hexfare.sim.world import historical_recipe

        if not spec.get("dataset_path"):
            raise ValueError("choose a prepared historical dataset")
        recipe = historical_recipe(
            load_workload(spec["dataset_path"]),
            drivers=int(spec.get("drivers", 20)),
            seed=int(spec.get("seed", 42)),
            config=config,
            surge=bool(spec.get("surge", False)),
        )
    else:
        values = {
            "seed": int(spec.get("seed", 42)),
            "drivers": int(spec.get("drivers", 20)),
            "riders": int(spec.get("riders", 30)),
            "duration_us": round(float(spec.get("seconds", 10)) * 1_000_000),
            "movement": spec.get("movement", "linear"),
            "surge": spec.get("surge", False),
        }
        for key in ("offer_loss", "decline_rate", "duplicate_rate", "price_elasticity"):
            if key in advanced:
                values[key] = float(advanced[key])
        for source, target, factor in (
            ("offer_delay_ms", "offer_delay_us", 1000),
            ("timer_delay_ms", "timer_delay_us", 1000),
            ("trip_seconds", "trip_us", 1_000_000),
        ):
            if advanced.get(source) is not None:
                values[target] = round(float(advanced[source]) * factor)
        recipe = scenario_recipe(Scenario(**values), config)
    if spec.get("road_graph_path"):
        from hexfare.routing.calibrate import calibrated_profile
        from hexfare.routing.graph import load_graph
        from hexfare.routing.road import Profile, bind_routing

        graph = load_graph(spec["road_graph_path"])
        if spec.get("travel_profile_path"):
            if "slowdown" in advanced or "max_snap_m" in advanced:
                raise ValueError("a calibrated profile cannot be silently overridden")
            profile = calibrated_profile(read_json(spec["travel_profile_path"]), graph)
        else:
            profile = Profile(
                slowdown=float(advanced.get("slowdown", 1)),
                max_snap_m=float(advanced.get("max_snap_m", 80)),
            )
        recipe = bind_routing(recipe, graph, profile, occupied_time=spec.get("occupied_time"))
    elif (
        any(k in advanced for k in ("slowdown", "max_snap_m"))
        or spec.get("travel_profile_path")
        or spec.get("occupied_time")
    ):
        raise ValueError("road settings require a prepared road graph")
    validate(recipe)
    return recipe


def source_receipt():
    source = Path(__file__).resolve()
    checkout = next(
        (
            parent
            for parent in source.parents
            if (parent / "pyproject.toml").is_file()
            and (parent / "src" / "hexfare" / "lab" / "worker.py").resolve() == source
        ),
        None,
    )

    def git(*args):
        if checkout is None:
            return None
        try:
            result = subprocess.run(
                ["git", *args], cwd=checkout, capture_output=True, text=True, timeout=3
            )
            return result.stdout.strip() if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    revision = git("rev-parse", "HEAD")
    return {
        "application_format": 1,
        "environment": provenance(),
        "revision": revision,
        "dirty": bool(git("status", "--porcelain")) if revision else None,
    }


def directed_control(recipe, output):
    output.mkdir()
    result = evaluate(recipe, control=True, materialize=False)
    try:
        if result.get("failure"):
            raise ValueError("healthy control failed")
        write_json(output / "recipe.json", recipe)
        with (output / "trace.jsonl").open("xb") as stream:
            for chunk in encoded_rows(result["tape"]):
                stream.write(chunk)
        hashes = {
            name: hashlib.sha256((output / name).read_bytes()).hexdigest()
            for name in ("recipe.json", "trace.jsonl")
        }
        write_json(
            output / "manifest.json",
            {
                "schema_version": 1,
                "artifact_kind": "directed_control",
                "environment": provenance(),
                "files": hashes,
                "trace_hash": result["trace_hash"],
            },
        )
    finally:
        result["tape"].close()


def execute_recipe(recipe, output, progress):
    if recipe["kind"] == "directed":
        if recipe.get("mutation_id") is None:
            path = output / "control"
            directed_control(recipe, path)
            return {
                "artifact_path": str(path),
                "metadata": index_evidence(path, output / "index.sqlite3"),
                "verification": Evidence(path).verify(),
            }
        result = evaluate(recipe, materialize=False)
        try:
            if not result.get("failure"):
                raise ValueError("planted example did not reproduce its expected failure")
            path = save_bundle(output / "failures", result, recipe)
        finally:
            result["tape"].close()
        control = output / "control"
        directed_control(recipe, control)
        metadata = index_evidence(path, output / "index.sqlite3")
        verification = Evidence(path).verify()
        control_metadata = index_evidence(control, output / "control-index.sqlite3")
        control_verification = Evidence(control).verify()
        return {
            "artifact_path": str(path),
            "metadata": metadata,
            "verification": verification,
            "children": [
                {
                    "title": "Healthy control",
                    "relation": "healthy_control",
                    "artifact_path": str(control),
                    "metadata": control_metadata,
                    "index_path": str(output / "control-index.sqlite3"),
                    "verification": control_verification,
                    "recipe": {**recipe, "mutation_id": None},
                }
            ],
        }
    try:
        result = run_to_directory(recipe, output / "evidence")
        path = output / "evidence"
        verification = {"verified": result["verified"], "trace_hash": result["trace_hash"]}
    except (CapturedFailure, IncompleteCapture) as exc:
        try:
            path = save_bundle(output / "failures", captured_execution(exc))
        finally:
            exc.recorder.tape.close()
        if isinstance(exc, IncompleteCapture):
            return {
                "artifact_path": str(path),
                "metadata": {
                    "kind": "incomplete",
                    "integrity": {"status": "invalid", "detail": str(exc)},
                    "capabilities": {"inspect": False, "export": True},
                },
                "verification": {"verified": False, "detail": "Incomplete capture"},
            }
        verification = Evidence(path).verify()
    progress("Indexing requests and events")
    return {
        "artifact_path": str(path),
        "metadata": index_evidence(path, output / "index.sqlite3"),
        "verification": verification,
    }


def study(spec, output, progress):
    """Resumable arm coordinator reusing the existing paired-study calculations."""
    from hexfare.studies import _finish

    seeds = int(spec.get("seeds", 2))
    policies = spec.get("policies", ["greedy", "batch"])
    deadline = float(spec.get("run_seconds", 120))
    if not 1 <= seeds <= 20 or not 0 < deadline <= 600:
        raise ValueError("study needs 1–20 seeds and an arm deadline up to 600 seconds")
    if (
        not policies
        or len(set(policies)) != len(policies)
        or not set(policies) <= {"greedy", "batch"}
    ):
        raise ValueError("choose greedy, batch, or both matching policies")
    datasets = spec.get("dataset_paths") or [None]
    arms = [policy + ("-surge" if surge else "") for policy in policies for surge in (False, True)]
    planned = len(datasets) * seeds * len(arms)
    if planned > 80 or not 0 < float(spec.get("seconds", 10)) <= 3600:
        raise ValueError("study exceeds the 80-arm or one-hour arrival-window budget")
    output.mkdir(exist_ok=True)
    identity = hashlib.sha256(canonical(spec)).hexdigest()
    inputs = {}
    for key in ("dataset_path", "road_graph_path", "travel_profile_path"):
        if spec.get(key):
            inputs[key] = hashlib.sha256(Path(spec[key]).read_bytes()).hexdigest()
    for index, path in enumerate(spec.get("dataset_paths", [])):
        inputs[f"dataset-{index}"] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    protocol = output / "protocol.json"
    environment = provenance()
    if protocol.exists():
        previous = read_json(protocol)
        if (
            previous["spec_hash"] != identity
            or previous.get("inputs", {}) != inputs
            or previous["environment"]["execution_hash"] != environment["execution_hash"]
            or previous["environment"]["python"] != environment["python"]
            or previous["environment"]["dependencies"] != environment["dependencies"]
        ):
            raise ValueError("study specification/environment changed; create a new study")
        report = read_json(output / "report.json")
        if (output / "attempts.json").exists():
            report["runs"] = read_json(output / "attempts.json")
    else:
        write_json(protocol, {"spec_hash": identity, "environment": environment, "inputs": inputs})
        report = {
            "schema_version": 1,
            "experiment": "paired_research_lab",
            "status": "in_progress",
            "environment": environment,
            "arms": arms,
            "runs": [],
            "comparisons": [],
            "planned_runs": planned,
            "datasets": [
                {k: v for k, v in read_json(path).items() if k != "trips"}
                for path in datasets
                if path
            ],
            "replication_unit": "dataset window and simulation seed",
            "assumptions": [
                "Identical potential arrivals and initial fleet within each pair.",
                "Surge is an uncalibrated sensitivity model, not a revenue or welfare claim.",
                "Wait conditions on committed requests; unmatched demand stays in outcomes.",
                "Small model replicates do not establish significance or causality.",
            ],
        }
        _finish(output, report)
    report["status"] = "in_progress"
    try:
        for window, dataset in enumerate(datasets):
            for seed in range(seeds):
                expected = None
                for arm in arms:
                    pair_id = f"window-{window:02}-seed-{seed:02}"
                    arm_id = f"{pair_id}-{arm}"
                    previous = next(
                        (
                            r
                            for r in reversed(report["runs"])
                            if r["id"] == arm_id and r["status"] == "complete"
                        ),
                        None,
                    )
                    if previous:
                        verification = replay_run(output / previous["path"])
                        if not verification["verified"]:
                            raise ValueError("completed study arm failed verification")
                        workload_hash = previous["workload_hash"]
                        if expected is not None and workload_hash != expected:
                            raise ValueError("paired workload identity differs")
                        expected = workload_hash
                        continue
                    completed = sum(r["status"] == "complete" for r in report["runs"])
                    progress(
                        f"Running {arm} · seed {seed} · window {window + 1}", completed, planned
                    )
                    recipe_spec = {
                        **spec,
                        "preset": "historical" if dataset else "baseline",
                        "seed": seed,
                        "policy": arm.removesuffix("-surge"),
                        "surge": arm.endswith("-surge"),
                        "dataset_path": dataset,
                        "advanced": {**spec.get("advanced", {}), "trip_seconds": 120},
                    }
                    recipe = compile_recipe(recipe_spec)
                    attempt = 1 + max(
                        [r.get("attempt", 1) for r in report["runs"] if r["id"] == arm_id]
                        + [
                            int(path.name.rsplit("-", 1)[1])
                            for path in (output / "runs").glob(f"{arm_id}-attempt-*")
                        ],
                        default=0,
                    )
                    arm_path = output / "runs" / f"{arm_id}-attempt-{attempt}"
                    arm_path.parent.mkdir(exist_ok=True)
                    request_path = output / f".arm-{arm_id}-{attempt}.json"
                    write_json(
                        request_path, {"kind": "arm", "recipe": recipe, "output": str(arm_path)}
                    )
                    try:
                        process = subprocess.run(
                            [sys.executable, "-m", "hexfare.lab.worker", str(request_path)],
                            capture_output=True,
                            text=True,
                            timeout=deadline,
                            check=False,
                        )
                        result_file = arm_path / "result.json"
                        if not result_file.exists():
                            raise ValueError(process.stderr[-2000:] or "study arm failed")
                        result = read_json(result_file)
                        if result.get("error"):
                            raise ValueError(result["error"])
                        artifact_path = Path(result["artifact_path"])
                        ev = Evidence(artifact_path)
                        if ev.kind == "failure":
                            record = {
                                "status": "failed",
                                "detail": "study arm captured a dispatch failure",
                                "failure_bundle": artifact_path.relative_to(output).as_posix(),
                                "path": artifact_path.relative_to(output).as_posix(),
                            }
                            raise CapturedArm(record)
                        summary = ev.summary
                        record = {
                            k: v
                            for k, v in summary.items()
                            if k not in {"tape", "frames", "final_state", "routing", "demand"}
                        }
                        record.update(
                            status="complete", path=artifact_path.relative_to(output).as_posix()
                        )
                    except subprocess.TimeoutExpired:
                        record = {"status": "timeout", "detail": "arm exceeded its wall deadline"}
                    except CapturedArm as exc:
                        record = exc.record
                    except ValueError as exc:
                        record = {"status": "failed", "detail": str(exc)}
                    record.update(
                        id=arm_id,
                        pair_id=pair_id,
                        arm=arm,
                        seed=seed,
                        window=window,
                        attempt=attempt,
                    )
                    report["runs"].append(record)
                    if record["status"] == "complete":
                        if expected is not None and record["workload_hash"] != expected:
                            raise ValueError("paired arms have different potential workloads")
                        expected = record["workload_hash"]
                    _finish(output, _latest_attempts(report))
                    write_json(output / "attempts.json", report["runs"])
                    if record["status"] != "complete":
                        report["status"] = "incomplete"
                        return _finish(output, _latest_attempts(report))
        report["status"] = "complete"
    except KeyboardInterrupt:
        report["status"] = "interrupted"
        _finish(output, _latest_attempts(report))
        raise
    return _finish(output, _latest_attempts(report))


def _latest_attempts(report):
    latest = {}
    for record in report["runs"]:
        latest[record["id"]] = record
    return {**report, "runs": list(latest.values())}


def main():
    request = read_json(sys.argv[1])
    output = Path(request["output"])
    output.mkdir(parents=True, exist_ok=True)

    def progress(message, completed=0, total=1):
        write_json(
            output / "progress.json",
            {"message": message, "completed": completed, "total": total, "updated_at": time.time()},
        )

    try:
        kind = request["kind"]
        progress("Starting " + kind)
        if kind in {"execute", "arm"}:
            recipe = request["recipe"]
            result = execute_recipe(recipe, output, progress)
        elif kind == "index":
            path = request["artifact_path"]
            result = {
                "artifact_path": path,
                "metadata": index_evidence(path, output / "index.sqlite3"),
            }
            ev = Evidence(path)
            if ev.recipe:
                result["recipe"] = ev.recipe
        elif kind == "import":
            source = Path(request["source_path"])
            if source.suffix.lower() == ".zip":
                path = extract_archive(source.read_bytes(), output / "imported")
            else:
                path = source
            ev = Evidence(path)
            result = {
                "artifact_path": str(path),
                "metadata": index_evidence(path, output / "index.sqlite3"),
            }
            application = output / "imported" / "application.json"
            if application.exists():
                result["application"] = read_json(application)
                result["children"] = []
                root = application.parent.resolve()
                for child in result["application"].get("related", []):
                    child_path = (root / child["entry"]).resolve()
                    if not child_path.is_relative_to(root):
                        raise ValueError("related evidence escapes export")
                    child_index = output / f"child-{len(result['children'])}.sqlite3"
                    child_ev = Evidence(child_path)
                    result["children"].append(
                        {
                            "artifact_path": str(child_path),
                            "index_path": str(child_index),
                            "metadata": index_evidence(child_path, child_index),
                            "title": child.get("title", "Related evidence"),
                            "relation": child.get("relation", "related"),
                            "recipe": child_ev.recipe,
                        }
                    )
            recipe = result.get("application", {}).get("recipe") or ev.recipe
            if recipe:
                validate(recipe)
                result["recipe"] = recipe
        elif kind == "verify":
            result = {"verification": Evidence(request["artifact_path"]).verify()}
        elif kind == "state":
            result = inspect_state(request["artifact_path"], int(request["event_index"]))
        elif kind == "reduce":
            from hexfare.sim.minimize import minimize

            reduced = minimize(
                request["artifact_path"],
                output / "reduced",
                max_runs=int(request.get("max_runs", 200)),
                max_seconds=float(request.get("max_seconds", 60)),
            )
            result = {"reduction": reduced}
            path = reduced.get("bundle") or reduced.get("reduced_bundle")
            if not path:
                manifests = list((output / "reduced").rglob("manifest.json"))
                path = str(manifests[0].parent) if manifests else None
            if path:
                result.update(
                    artifact_path=path,
                    metadata=index_evidence(path, output / "index.sqlite3"),
                    recipe=Evidence(path).recipe,
                )
        elif kind == "study":
            study_path = Path(request["study_path"])
            report = study(request["spec"], study_path, progress)
            result = {
                "artifact_path": str(study_path),
                "metadata": Evidence(study_path).metadata(),
                "study_status": report["status"],
            }
        elif kind == "prepare":
            result = prepare(request["spec"], output)
        else:
            raise ValueError("unknown application operation")
        progress("Finished", 1, 1)
        write_json(output / "result.json", result)
    except KeyboardInterrupt:
        write_json(output / "result.json", {"cancelled": True})
        raise SystemExit(130) from None
    except Exception as exc:
        write_json(output / "result.json", {"error": str(exc), "type": type(exc).__name__})
        raise SystemExit(1) from exc


def prepare(spec, output):
    kind = spec.get("kind", "dataset")
    if kind == "dataset":
        from hexfare.data.trips import normalize

        value = normalize(
            spec["source_path"],
            start=spec["start"],
            seconds=float(spec.get("seconds", 600)),
            limit=int(spec.get("limit", 1000)),
        )
    elif kind == "roads":
        from hexfare.routing.graph import import_osm

        value = import_osm(
            spec["source_path"], retain_complete_ways=bool(spec.get("retain_complete_ways", False))
        )
    elif kind == "calibration":
        from hexfare.data.trips import load_workload
        from hexfare.routing.calibrate import calibrate
        from hexfare.routing.graph import load_graph

        value = calibrate(
            load_graph(spec["road_graph_path"]),
            load_workload(spec["dataset_path"]),
            seed=int(spec.get("seed", 0)),
        )
    elif kind == "fetch_dataset":
        from hexfare.data.trips import fetch_tlc, normalize

        fetch_tlc(
            output / "source.csv",
            start=spec["start"],
            seconds=float(spec.get("seconds", 600)),
            limit=int(spec.get("limit", 1000)),
            bbox=spec.get("bbox"),
        )
        value = normalize(
            output / "source.csv",
            start=spec["start"],
            seconds=float(spec.get("seconds", 600)),
            limit=int(spec.get("limit", 1000)),
        )
        kind = "dataset"
    elif kind == "fetch_roads":
        from hexfare.routing.graph import fetch_osm, import_osm

        fetch_osm(output / "source.osm", spec["bbox"], source=spec.get("source", "roads"))
        value = import_osm(output / "source.osm")
        kind = "roads"
    else:
        raise ValueError("unsupported preparation")
    path = output / "prepared.json"
    write_json(path, value)
    summary = {k: v for k, v in value.items() if k not in {"trips", "nodes", "edges"}}
    return {
        "artifact_path": str(path),
        "metadata": {
            "kind": kind,
            "summary": summary,
            "integrity": {"status": "valid"},
            "capabilities": {"inspect": True, "export": True},
        },
    }


class CapturedArm(Exception):
    def __init__(self, record):
        self.record = record


if __name__ == "__main__":
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    main()
