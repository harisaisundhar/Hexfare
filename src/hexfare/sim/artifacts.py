"""Immutable, checksummed local failure bundles. Never load executable artifact code."""

import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path

from hexfare.core.events import decode_event
from hexfare.provenance import provenance
from hexfare.sim.checks import Violation
from hexfare.sim.recipe import actor_for, fingerprint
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
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
    target = root / f"failure-{uuid.uuid4().hex}"
    values = {
        "recipe.json": canonical(recipe),
        "failure.json": canonical(execution["failure"]),
        "trace.jsonl": b"".join(canonical(row) + b"\n" for row in execution["tape"]),
    }
    if reduction is not None:
        values["reduction.json"] = canonical(reduction)
    try:
        hashes = {}
        for name, data in values.items():
            if len(data) > MAX_BYTES:
                raise ValueError("failure bundle exceeds diagnostic file limit")
            with (temporary / name).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            hashes[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        manifest = {
            "schema_version": 2,
            "artifact_kind": "failure",
            "complete": True,
            "environment": provenance(),
            "files": hashes,
            "fingerprint": fingerprint(execution["failure"]),
            "trace_hash": execution["trace_hash"],
            "config": recipe["config"] if recipe else execution.get("config", {}),
            "mutation_id": recipe["mutation_id"] if recipe else None,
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
    if set(manifest["files"]) not in (set(FILES), set(FILES) | {"reduction.json"}):
        raise ValueError("unknown or missing bundle files")
    data = {}
    for name, expected in manifest["files"].items():
        file = root / name
        if file.is_symlink() or file.stat().st_size > MAX_BYTES:
            raise ValueError("invalid bundle file")
        content = file.read_bytes()
        if (
            len(content) != expected["bytes"]
            or hashlib.sha256(content).hexdigest() != expected["sha256"]
        ):
            raise ValueError(f"checksum mismatch: {name}")
        data[name] = (
            [json.loads(line) for line in content.splitlines()]
            if name.endswith(".jsonl")
            else json.loads(content)
        )
    if fingerprint(data["failure.json"]) != manifest["fingerprint"]:
        raise ValueError("manifest and failure descriptor disagree")
    return manifest, data


def replay_bundle(path):
    manifest, data = load_bundle(path)
    current = provenance()
    if manifest["environment"]["source_hash"] != current["source_hash"]:
        raise ValueError("execution source differs; use the original checkout for exact replay")
    if manifest["environment"]["python"] != current["python"] or manifest["environment"][
        "dependencies"
    ].get("h3") != current["dependencies"].get("h3"):
        raise ValueError("Python/H3 environment differs from recorded execution")
    recorder = Recorder(actor_for(manifest["mutation_id"], manifest["config"]))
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
    return {
        "failure": {**recorder.failure, "mutation_id": None},
        "tape": recorder.tape,
        "trace_hash": recorder.hexdigest(),
        "config": asdict(recorder.actor.config),
    }
