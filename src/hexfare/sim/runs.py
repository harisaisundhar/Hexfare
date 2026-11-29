"""Portable successful runs: streaming traces and separately bounded viewer frames."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from hexfare.sim.artifacts import MAX_BYTES, _sync_directory, ensure_compatible
from hexfare.sim.trace import FileTrace, canonical, encoded_rows
from hexfare.sim.world import replay

FILES = {"summary.json", "trace.jsonl", "frames.jsonl", "final_state.json"}


def save_run(output, result):
    output = Path(output)
    if output.exists():
        raise ValueError("run output must be a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".partial-run-", dir=output.parent))
    hashes = {}
    summary = {k: v for k, v in result.items() if k not in {"tape", "frames", "final_state"}}
    streams = {
        "summary.json": [canonical(summary)],
        "final_state.json": [canonical(result["final_state"])],
        "trace.jsonl": encoded_rows(result["tape"]),
        "frames.jsonl": encoded_rows(result["frames"]),
    }
    for name, chunks in streams.items():
        digest, size = hashlib.sha256(), 0
        with (temporary / name).open("xb") as stream:
            for chunk in chunks:
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError(f"run file exceeds 64 MiB diagnostic limit: {name}")
                stream.write(chunk)
                digest.update(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        hashes[name] = {"sha256": digest.hexdigest(), "bytes": size}
    manifest = {
        "schema_version": 3,
        "artifact_kind": "run",
        "complete": True,
        "files": hashes,
        "environment": result["environment"],
        "config": result["config"],
        "trace_hash": result["trace_hash"],
    }
    with (temporary / "manifest.json").open("xb") as stream:
        stream.write(canonical(manifest))
        stream.flush()
        os.fsync(stream.fileno())
    _sync_directory(temporary)
    temporary.rename(output)
    _sync_directory(output.parent)
    return output


def load_run(path, *, viewer=False):
    path = Path(path)
    root = path if path.is_dir() else path.parent
    file = root / "manifest.json"
    if file.is_symlink() or file.stat().st_size > 1_000_000:
        raise ValueError("invalid run manifest")
    manifest = json.loads(file.read_text())
    if (
        manifest.get("schema_version") != 3
        or manifest.get("artifact_kind") != "run"
        or manifest.get("complete") is not True
        or set(manifest["files"]) != FILES
    ):
        raise ValueError("unsupported or incomplete successful run")
    for name, expected in manifest["files"].items():
        file = root / name
        if file.is_symlink() or file.stat().st_size > MAX_BYTES:
            raise ValueError("invalid run file")
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if file.stat().st_size != expected["bytes"] or digest != expected["sha256"]:
            raise ValueError(f"checksum mismatch: {name}")
    result = json.loads((root / "summary.json").read_text())
    if (
        result["trace_hash"] != manifest["trace_hash"]
        or result["config"] != manifest["config"]
        or result["environment"] != manifest["environment"]
    ):
        raise ValueError("run summary and manifest disagree")
    result["tape"] = FileTrace(root / "trace.jsonl", manifest["files"]["trace.jsonl"])
    result["frames"] = FileTrace(root / "frames.jsonl", manifest["files"]["frames.jsonl"])
    if viewer:
        result["frames"] = list(result["frames"])
    return manifest, result


def replay_run(path):
    manifest, result = load_run(path)
    ensure_compatible(manifest)
    return replay(result)


def run_to_directory(recipe, output, *, capture_frames=True):
    from hexfare.sim.world import run_scenario

    if Path(output).exists():
        raise ValueError("run output must be a new directory")
    result = run_scenario(recipe, capture_frames=capture_frames)
    try:
        path = save_run(output, result)
        verification = replay_run(path)
        return {
            k: v
            for k, v in result.items()
            if k not in {"tape", "frames", "final_state", "demand", "pricing", "routing"}
        } | {"path": str(path), "verified": verification["verified"]}
    finally:
        result["tape"].close()
