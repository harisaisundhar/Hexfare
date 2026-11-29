"""Immutable, checksummed local failure bundles. Never load executable artifact code."""

import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path

from hexfare.core.effects import Solve
from hexfare.core.events import decode_event
from hexfare.provenance import provenance
from hexfare.sim.checks import Violation
from hexfare.sim.recipe import actor_for, fingerprint
from hexfare.sim.trace import FileTrace, encoded_rows
from hexfare.sim.world import CapturedFailure, Recorder, canonical

FILES = ("recipe.json", "trace.jsonl", "failure.json")
MAX_BYTES = 64 * 1024 * 1024


def _sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def save_bundle(root, execution, recipe=None, *, reduction=None):
    if not execution.get("failure"):
        raise ValueError("only failing executions can be saved as failure bundles")
    recipe = recipe if recipe is not None else execution.get("recipe")
    complete = not execution.get("capture_error")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
    target = root / f"{'failure' if complete else 'incomplete'}-{uuid.uuid4().hex}"
    values = {
        "recipe.json": canonical(recipe),
        "failure.json": canonical(execution["failure"]),
    }
    if reduction is not None:
        values["reduction.json"] = canonical(reduction)
    if not complete:
        values["capture_error.json"] = canonical(execution["capture_error"])
    routing = recipe.get("routing") if recipe else execution.get("routing")
    if routing is not None:
        values["routing.json"] = canonical(routing)
    try:
        hashes = {}
        for name in [*values, "trace.jsonl"]:
            chunks = encoded_rows(execution["tape"]) if name == "trace.jsonl" else [values[name]]
            digest, size = hashlib.sha256(), 0
            with (temporary / name).open("xb") as stream:
                for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("failure bundle exceeds diagnostic file limit")
                    stream.write(chunk)
                    digest.update(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            hashes[name] = {"sha256": digest.hexdigest(), "bytes": size}
        manifest = {
            "schema_version": 2,
            "artifact_kind": "failure",
            "complete": complete,
            "environment": provenance(),
            "files": hashes,
            "fingerprint": fingerprint(execution["failure"]),
            "trace_hash": execution["trace_hash"],
            "config": recipe["config"] if recipe else execution.get("config", {}),
            "mutation_id": recipe["mutation_id"] if recipe else None,
            "trace_limits": execution.get("trace_limits", {}),
        }
        with (temporary / "manifest.json").open("xb") as stream:
            stream.write(canonical(manifest))
            stream.flush()
            os.fsync(stream.fileno())
        _sync_directory(temporary)
        temporary.rename(target)
        _sync_directory(root)
        return target
    except Exception:
        # Keep the partial bundle: it may be the only surviving diagnostic evidence.
        raise


def load_bundle(path):
    path = Path(path)
    root = path if path.is_dir() else path.parent
    manifest_path = root / "manifest.json"
    if manifest_path.is_symlink() or manifest_path.stat().st_size > 1_000_000:
        raise ValueError("manifest too large")
    manifest = json.loads(manifest_path.read_text())
    if (
        manifest.get("schema_version") != 2
        or manifest.get("artifact_kind") != "failure"
        or manifest.get("complete") is not True
    ):
        raise ValueError("unsupported or incomplete failure bundle")
    if not set(FILES) <= set(manifest["files"]) <= set(FILES) | {"reduction.json", "routing.json"}:
        raise ValueError("unknown or missing bundle files")
    data = {}
    for name, expected in manifest["files"].items():
        file = root / name
        if file.is_symlink() or file.stat().st_size > MAX_BYTES:
            raise ValueError("invalid bundle file")
        digest, size = hashlib.sha256(), 0
        with file.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("invalid bundle file")
                digest.update(chunk)
        if size != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
            raise ValueError(f"checksum mismatch: {name}")
        data[name] = (
            FileTrace(file, expected) if name.endswith(".jsonl") else json.loads(file.read_bytes())
        )
    if fingerprint(data["failure.json"]) != manifest["fingerprint"]:
        raise ValueError("manifest and failure descriptor disagree")
    return manifest, data


def ensure_compatible(manifest, *, reevaluate=False):
    current = provenance()
    key = "execution_hash" if "execution_hash" in manifest["environment"] else "source_hash"
    if manifest["environment"][key] != current[key]:
        raise ValueError("execution source differs; use the original checkout for exact replay")
    if manifest["environment"]["python"] != current["python"] or manifest["environment"][
        "dependencies"
    ].get("h3") != current["dependencies"].get("h3"):
        raise ValueError("Python/H3 environment differs from recorded execution")
    needs_solver = reevaluate or manifest.get("fingerprint", {}).get("phase") == "solver"
    if (
        needs_solver
        and manifest["config"].get("policy", "greedy") == "batch"
        and any(
            manifest["environment"]["dependencies"].get(name) != current["dependencies"].get(name)
            for name in ("scipy", "numpy")
        )
    ):
        raise ValueError("batch solver environment differs from recorded execution")


def replay_bundle(path):
    manifest, data = load_bundle(path)
    ensure_compatible(manifest)
    recorder = Recorder(
        actor_for(manifest["mutation_id"], manifest["config"], data.get("routing.json")),
        trace_limits=manifest.get("trace_limits"),
    )
    try:
        return _replay(manifest, data, recorder)
    finally:
        recorder.tape.close()


def _replay(manifest, data, recorder):
    for index, row in enumerate(data["trace.jsonl"]):
        if recorder.failure is not None:
            raise ValueError("failure trace contains rows after its first failure")
        try:
            if row.get("observation") == "finalize":
                recorder.finalize()
            elif row.get("observation") == "harness":
                if len(recorder.tape) < 2_000_000 or row["failure"]["check_id"] != "STORM":
                    raise ValueError("unsupported harness observation")
                recorder.fail(Violation("STORM", "two million event budget exceeded"), "harness")
            elif row.get("observation") == "capture":
                if not recorder.tape.near_limit or row["failure"]["check_id"] != "TRACE_BUDGET":
                    raise ValueError("unsupported capture observation")
                recorder.fail(
                    Violation("TRACE_BUDGET", "trace byte budget exhausted before next step"),
                    "capture",
                )
            elif row.get("observation") == "solver":
                expected = {"type": "Solve", "data": row["effect"]}
                if not len(recorder.tape) or expected not in recorder.tape[-1].get("effects", []):
                    raise ValueError("solver observation has no preceding solve effect")
                recorder.solve(Solve(**row["effect"]))
            elif row.get("observation") == "routing":
                if recorder.actor.routing is None:
                    raise ValueError("routing observation requires a frozen road model")
                recorder.route(
                    row["start"],
                    row["end"],
                    row["request_id"],
                    row["at_us"],
                    required=row["required"],
                )
            else:
                recorder.apply(decode_event(row["event"]), row["at_us"])
        except CapturedFailure:
            pass
        if canonical(recorder.tape[-1]) != canonical(row):
            raise ValueError(f"failure replay diverged at row {index}")
    failure = recorder.failure
    if failure:
        failure = {**failure, "mutation_id": manifest["mutation_id"]}
    if (
        fingerprint(failure) != manifest["fingerprint"]
        or recorder.hexdigest() != manifest["trace_hash"]
    ):
        raise ValueError("failure replay fingerprint or final digest diverged")
    return {
        "verified": True,
        "expected_failure": manifest["fingerprint"],
        "events": len(recorder.tape),
        "trace_hash": recorder.hexdigest(),
    }


def captured_execution(failure):
    recorder = failure.recorder
    descriptor = recorder.failure or {
        "category": "capture",
        "check_id": "INCOMPLETE_TRACE",
        "check_version": 1,
        "phase": "capture",
        "operation_kind": "Observation",
        "subject_roots": {},
        "detail": str(failure),
    }
    result = {
        "failure": {
            **descriptor,
            "mutation_id": recorder.recipe["mutation_id"] if recorder.recipe else None,
        },
        "tape": recorder.tape,
        "trace_hash": recorder.hexdigest(),
        "config": asdict(recorder.actor.config),
        "recipe": recorder.recipe,
        "trace_limits": recorder.tape.limits,
        "routing": recorder.actor.routing.spec if recorder.actor.routing else None,
    }
    if getattr(failure, "capture_error", None):
        result["capture_error"] = failure.capture_error
    return result
