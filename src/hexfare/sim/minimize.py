"""Sequential group deletion with supervised trials and honest minimality status."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from hexfare.sim.artifacts import ensure_compatible, load_bundle, replay_bundle, save_bundle
from hexfare.sim.recipe import fingerprint, validate
from hexfare.sim.trace import FileTrace
from hexfare.sim.world import canonical


def minimize(path, output, *, max_runs=200, max_seconds=60, candidate_seconds=5):
    if not 1 <= max_runs <= 10_000 or not 0 < max_seconds <= 3600 or candidate_seconds <= 0:
        raise ValueError("invalid reduction budget")
    if Path(output).exists():
        raise ValueError("reduction output must be a new directory")
    with tempfile.TemporaryDirectory(prefix="hexfare-reduce-") as workspace:
        return _minimize(path, output, max_runs, max_seconds, candidate_seconds, Path(workspace))


def _minimize(path, output, max_runs, max_seconds, candidate_seconds, workspace):
    manifest, files = load_bundle(path)
    ensure_compatible(manifest, reevaluate=True)
    recipe = files["recipe.json"]
    if not recipe:
        raise ValueError("unsupported_reduction: bundle has no regenerable recipe")
    validate(recipe)
    target = manifest["fingerprint"]
    if (
        target["phase"] in {"solver", "capture", "harness", "routing"}
        or target["check_id"] == "RoutingBudgetError"
    ):
        raise ValueError("unsupported_reduction: infrastructure/resource failures are capture-only")
    deadline, runs = time.monotonic() + max_seconds, 0
    counts = {"TARGET": 0, "CLEAN": 0, "UNRESOLVED": 0}
    cache, attempts = {}, []
    trial_path = workspace / "trial.jsonl"

    def retain(execution, retained):
        # Never overwrite the current best while a copy can be interrupted.
        for file in workspace.glob("best-*.jsonl"):
            if best is None or file != best["tape"].path:
                file.unlink()
        best_path = workspace / f"best-{runs}.jsonl"
        shutil.copyfile(trial_path, best_path)
        return {**execution, "tape": FileTrace(best_path), "retained_groups": list(retained)}

    def trial(groups, *, control=False, cached=True):
        nonlocal runs
        candidate = {**recipe, "enabled_groups": list(groups)}
        key = hashlib.sha256(canonical([candidate, control])).hexdigest()
        if cached and key in cache:
            return cache[key]
        remaining = deadline - time.monotonic()
        if runs >= max_runs or remaining <= 0:
            raise TimeoutError("reduction budget exhausted")
        runs += 1
        try:
            child = subprocess.run(
                [sys.executable, "-m", "hexfare.sim.worker"],
                input=canonical(
                    {"recipe": candidate, "control": control, "trace_path": str(trial_path)}
                ).decode(),
                text=True,
                capture_output=True,
                timeout=min(candidate_seconds, remaining),
                check=False,
            )
            if child.returncode:
                result = {
                    "outcome": "UNRESOLVED",
                    "reason": "worker failed",
                    "diagnostic": child.stderr[-2000:],
                }
            else:
                result = json.loads(child.stdout)
                if result["outcome"] == "FAILURE":
                    result["tape"] = FileTrace(trial_path)
        except subprocess.TimeoutExpired:
            result = {"outcome": "UNRESOLVED", "reason": "worker timeout"}
        status = (
            "TARGET"
            if fingerprint(result.get("failure")) == target
            else "CLEAN"
            if result["outcome"] == "CLEAN"
            else "UNRESOLVED"
        )
        counts[status] += 1
        attempts.append(
            {
                "group_count": len(groups),
                "candidate_hash": key,
                "control": control,
                "outcome": status,
                "reason": result.get("reason"),
            }
        )
        # TARGET traces live in a reused trial file; rerun rather than cache stale paths.
        if status == "CLEAN":
            cache[key] = status, result
        return status, result

    groups = sorted(recipe["enabled_groups"])
    best = None
    status = "budget_exhausted"
    verified = False
    control_required = recipe["mutation_id"] is not None
    control_clean = None
    try:
        hashes = []
        for _ in range(3):
            found, execution = trial(groups, cached=False)
            if found != "TARGET":
                raise ValueError("original recipe does not stably reproduce the target")
            if execution["trace_hash"] != manifest["trace_hash"]:
                raise ValueError("original recipe does not reproduce the recorded trace")
            hashes.append(execution["trace_hash"])
            best = retain(execution, groups)
        if set(hashes) != {manifest["trace_hash"]}:
            raise ValueError("original recipe does not reproduce the recorded trace")
        granularity = 2
        while len(groups) >= 2:
            size = (len(groups) + granularity - 1) // granularity
            improved = False
            for start in range(0, len(groups), size):
                candidate = groups[:start] + groups[start + size :]
                found, execution = trial(candidate)
                if found == "TARGET":
                    groups, best, improved = candidate, retain(execution, candidate), True
                    granularity = max(2, granularity - 1)
                    break
            if not improved:
                if granularity >= len(groups):
                    break
                granularity = min(len(groups), granularity * 2)
        # Restart after every accepted deletion, including a zero-group candidate.
        while True:
            unresolved = False
            for group in groups:
                candidate = [g for g in groups if g != group]
                found, execution = trial(candidate)
                if found == "TARGET":
                    groups, best = candidate, retain(execution, candidate)
                    break
                unresolved |= found == "UNRESOLVED"
            else:
                status = "reduced_with_unresolved" if unresolved else "one_minimal"
                break
        expected_hash = best["trace_hash"]
        for _ in range(3):
            found, execution = trial(groups, cached=False)
            if found != "TARGET" or execution["trace_hash"] != expected_hash:
                raise ValueError("reduced recipe is not replay-stable")
        verified = True
        if control_required:
            found, _ = trial(groups, control=True, cached=False)
            control_clean = found == "CLEAN"
            if not control_clean:
                status = "control_unresolved"
    except TimeoutError:
        status = "budget_exhausted"
    except KeyboardInterrupt:
        status = "interrupted"
    if best is None:
        if status == "interrupted":
            raise KeyboardInterrupt
        raise ValueError("no verified failing candidate within budget")
    groups = best["retained_groups"]
    reduced = {**recipe, "enabled_groups": groups}
    report = {
        "status": status,
        "one_minimal": status == "one_minimal"
        and verified
        and (not control_required or control_clean),
        "verified_three_times": verified,
        "control_clean": control_clean,
        "control_required": control_required,
        "reduction_unit": "complete driver/request roots"
        if recipe["kind"] in {"synthetic", "historical"}
        else "complete directed operation groups",
        "original_groups": recipe["enabled_groups"],
        "retained_groups": groups,
        "runs": runs,
        "outcomes": counts,
        "attempts": attempts,
        "original_trace_hash": manifest["trace_hash"],
        "max_runs": max_runs,
        "max_seconds": max_seconds,
    }
    bundle = save_bundle(output, best, reduced, reduction=report)
    replay_bundle(bundle)
    return {**report, "bundle": str(bundle)}
