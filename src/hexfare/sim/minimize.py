"""Sequential group deletion with supervised trials and honest minimality status."""

import json
import subprocess
import sys
import time
from pathlib import Path

from hexfare.provenance import provenance
from hexfare.sim.artifacts import load_bundle, save_bundle
from hexfare.sim.recipe import fingerprint
from hexfare.sim.world import canonical


def minimize(path, output, *, max_runs=200, max_seconds=60, candidate_seconds=5):
    if not 1 <= max_runs <= 10_000 or not 0 < max_seconds <= 3600 or candidate_seconds <= 0:
        raise ValueError("invalid reduction budget")
    if Path(output).exists():
        raise ValueError("reduction output must be a new directory")
    manifest, files = load_bundle(path)
    if manifest["environment"]["source_hash"] != provenance()["source_hash"]:
        raise ValueError("execution source differs; minimize from the original checkout")
    recipe = files["recipe.json"]
    if (
        not recipe
        or recipe.get("kind") != "directed"
        or recipe["config"].get("policy", "greedy") != "greedy"
    ):
        raise ValueError("unsupported_reduction: this increment supports directed greedy recipes")
    target = manifest["fingerprint"]
    deadline, runs = time.monotonic() + max_seconds, 0
    counts = {"TARGET": 0, "CLEAN": 0, "UNRESOLVED": 0}
    cache, attempts = {}, []

    def trial(groups, *, control=False, cached=True):
        nonlocal runs
        candidate = {**recipe, "enabled_groups": list(groups)}
        key = canonical([candidate, control])
        if cached and key in cache:
            return cache[key]
        remaining = deadline - time.monotonic()
        if runs >= max_runs or remaining <= 0:
            raise TimeoutError("reduction budget exhausted")
        runs += 1
        try:
            child = subprocess.run(
                [sys.executable, "-m", "hexfare.sim.worker"],
                input=json.dumps({"recipe": candidate, "control": control}),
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
                "groups": list(groups),
                "control": control,
                "outcome": status,
                "reason": result.get("reason"),
            }
        )
        if status != "UNRESOLVED":
            cache[key] = status, result
        return status, result

    groups = sorted(recipe["enabled_groups"])
    best = None
    status = "budget_exhausted"
    verified = False
    control_clean = False
    try:
        hashes = []
        for _ in range(3):
            found, execution = trial(groups, cached=False)
            if found != "TARGET":
                raise ValueError("original recipe does not stably reproduce the target")
            hashes.append(execution["trace_hash"])
            best = execution
        if len(set(hashes)) != 1:
            raise ValueError("original recipe is nondeterministic")
        granularity = 2
        while len(groups) >= 2:
            size = (len(groups) + granularity - 1) // granularity
            improved = False
            for start in range(0, len(groups), size):
                candidate = groups[:start] + groups[start + size :]
                found, execution = trial(candidate)
                if found == "TARGET":
                    groups, best, improved = candidate, execution, True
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
                    groups, best = candidate, execution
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
        found, _ = trial(groups, control=True, cached=False)
        control_clean = found == "CLEAN"
        if not control_clean:
            status = "control_unresolved"
    except TimeoutError:
        status = "budget_exhausted"
    if best is None:
        raise ValueError("no verified failing candidate within budget")
    reduced = {**recipe, "enabled_groups": groups}
    report = {
        "status": status,
        "one_minimal": status == "one_minimal" and verified and control_clean,
        "verified_three_times": verified,
        "control_clean": control_clean,
        "reduction_unit": "complete directed operation groups",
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
    return {**report, "bundle": str(bundle)}
