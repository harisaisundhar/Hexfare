"""Paired local research protocol. Each arm is bounded by a supervised child."""

import csv
import json
import math
import subprocess
import sys
from pathlib import Path

from hexfare.core.model import Config
from hexfare.data.trips import load_workload
from hexfare.provenance import provenance
from hexfare.sim.metrics import quantiles
from hexfare.sim.trace import canonical
from hexfare.sim.world import Scenario, historical_recipe, keyed, scenario_recipe
from hexfare.storage import write_json


def paired_summary(runs, baseline, arm):
    by_pair = {}
    for run in runs:
        if run["status"] == "complete":
            by_pair.setdefault(run["pair_id"], {})[run["arm"]] = run
    deltas, wait_deltas = [], []
    for pair in by_pair.values():
        if baseline not in pair or arm not in pair:
            continue
        before, after = pair[baseline]["metrics"], pair[arm]["metrics"]
        if before["commit_fraction"] is not None and after["commit_fraction"] is not None:
            deltas.append(after["commit_fraction"] - before["commit_fraction"])
        old, new = (
            before["request_to_pickup_ms_conditional"]["mean"],
            after["request_to_pickup_ms_conditional"]["mean"],
        )
        if old is not None and new is not None:
            wait_deltas.append(new - old)
    interval = None
    if len(deltas) >= 5:
        samples = sorted(
            sum(
                deltas[min(len(deltas) - 1, int(keyed(0, arm, draw, i) * len(deltas)))]
                for i in range(len(deltas))
            )
            / len(deltas)
            for draw in range(1000)
        )
        interval = [samples[24], samples[974]]
    return {
        "baseline": baseline,
        "arm": arm,
        "pairs": len(deltas),
        "mean_commit_fraction_difference": sum(deltas) / len(deltas) if deltas else None,
        "mean_conditional_wait_difference_ms": sum(wait_deltas) / len(wait_deltas)
        if wait_deltas
        else None,
        "conditional_wait_pairs": len(wait_deltas),
        "exploratory_paired_bootstrap_95_percent_interval": interval,
        "interval_note": (
            "1000 deterministic resamples of model replicates; "
            "omitted below five pairs; not population evidence"
        ),
    }


def research(
    output,
    *,
    datasets=(),
    seeds=2,
    drivers=20,
    riders=80,
    seconds=120,
    policies=("greedy", "batch"),
    run_seconds=120,
    graph=None,
    travel_profile=None,
    occupied_time=None,
):
    if not 1 <= seeds <= 20 or not 1 <= len(policies) <= 2 or len(set(policies)) != len(policies):
        raise ValueError("invalid research replicate/policy budget")
    if (
        not set(policies) <= {"greedy", "batch"}
        or not math.isfinite(run_seconds)
        or not 0 < run_seconds <= 600
    ):
        raise ValueError("invalid research policy or run deadline")
    if not 0 < seconds <= 3600:
        raise ValueError("synthetic research window must be <=1h")
    Scenario(drivers=drivers, riders=riders, duration_us=round(seconds * 1_000_000))
    workloads = [load_workload(path) for path in datasets] or [None]
    if len(workloads) * seeds * len(policies) * 2 > 80:
        raise ValueError("study exceeds 80-arm budget")
    output = Path(output)
    if output.exists():
        raise ValueError("study output must be a new directory")
    output.mkdir(parents=True)
    (output / "runs").mkdir()
    arms = [
        f"{policy}{'-surge' if surge else ''}" for policy in policies for surge in (False, True)
    ]
    report = {
        "schema_version": 1,
        "experiment": "paired_research_lab",
        "status": "in_progress",
        "environment": provenance(),
        "arms": arms,
        "runs": [],
        "comparisons": [],
        "planned_runs": len(workloads) * seeds * len(arms),
        "datasets": [
            {k: v for k, v in workload.items() if k != "trips"}
            for workload in workloads
            if workload is not None
        ],
        "replication_unit": (
            "dataset window and simulation seed; "
            "seeds vary fleet/fault draws, not historical demand"
        ),
        "assumptions": [
            "Identical potential trip arrivals, destinations and initial fleet in each paired arm.",
            "Straight-line movement; pickup time is haversine distance / configured speed.",
            "Historical meter-engagement is a request-time proxy; observed trip duration retained.",
            "Surge uses EWMA demand/supply pressure; admission probability = multiplier ** -0.5.",
            "Price response is an uncalibrated sensitivity model; no revenue or welfare claim.",
            "Commit fraction includes price-balked and unmatched potential demand.",
            "Wait statistics condition on commitment; different arms can serve different cohorts.",
            "Small model replicates do not establish significance or real-world causality.",
        ],
    }
    write_json(output / "report.json", report)
    if graph is not None:
        if occupied_time == "model" or (occupied_time is None and workloads == [None]):
            report["assumptions"][2] = (
                "Occupied duration follows the frozen road profile; "
                "observations remain source provenance."
            )
        report["assumptions"][1] = (
            "Frozen directed roads and bounded connectors; "
            "explicit speed/turn profile, no live traffic."
        )
        report["assumptions"] += [
            "Unavailable routes remain in outcomes; surge pressure counts routable demand.",
            "Fleet/synthetic endpoints use graph nodes; historical endpoints are unchanged.",
            "The frozen map snapshot is not a reconstruction of historical road conditions.",
        ]
    try:
        for window, workload in enumerate(workloads):
            for seed in range(seeds):
                expected_hash = None
                for arm in arms:
                    policy, surge = arm.removesuffix("-surge"), arm.endswith("-surge")
                    config = Config(policy=policy)
                    if workload:
                        recipe = historical_recipe(
                            workload, drivers=drivers, seed=seed, config=config, surge=surge
                        )
                    else:
                        scenario = Scenario(
                            seed=seed,
                            drivers=drivers,
                            riders=riders,
                            duration_us=round(seconds * 1_000_000),
                            trip_us=120_000_000,
                            surge=surge,
                        )
                        recipe = scenario_recipe(scenario, config)
                    if graph is not None:
                        from hexfare.routing.road import bind_routing

                        recipe = bind_routing(
                            recipe, graph, travel_profile, occupied_time=occupied_time
                        )
                    pair_id = f"window-{window:02}-seed-{seed:02}"
                    identity = f"{pair_id}-{arm}"
                    run_path = output / "runs" / identity
                    try:
                        child = subprocess.run(
                            [sys.executable, "-m", "hexfare.sim.study_worker"],
                            input=canonical({"recipe": recipe, "output": str(run_path)}).decode(),
                            capture_output=True,
                            text=True,
                            timeout=run_seconds,
                            check=False,
                        )
                        if child.stdout.strip():
                            result = json.loads(child.stdout)
                        else:
                            result = {"status": "failed", "detail": child.stderr[-2000:]}
                        if child.returncode and result["status"] == "complete":
                            result = {"status": "failed", "detail": "worker exited unsuccessfully"}
                    except subprocess.TimeoutExpired:
                        result = {
                            "status": "timeout",
                            "detail": "study arm exceeded its wall-clock budget",
                        }
                    result = {
                        **result,
                        "id": identity,
                        "pair_id": pair_id,
                        "arm": arm,
                        "seed": seed,
                        "window": window,
                        "path": f"runs/{identity}",
                    }
                    if result["status"] == "complete":
                        if expected_hash is not None and result["workload_hash"] != expected_hash:
                            raise ValueError(
                                "paired arms changed exogenous demand or initial fleet"
                            )
                        expected_hash = result["workload_hash"]
                    report["runs"].append(result)
                    write_json(output / "report.json", report)
                    if result["status"] != "complete":
                        report["status"] = "incomplete"
                        return _finish(output, report)
        report["status"] = "complete"
    except KeyboardInterrupt:
        report["status"] = "interrupted"
    except Exception:
        report["status"] = "failed"
        _finish(output, report)
        raise
    return _finish(output, report)


def _finish(output, report):
    baseline = report["arms"][0]
    report["comparisons"] = [
        paired_summary(report["runs"], baseline, arm) for arm in report["arms"][1:]
    ]
    report["completed_runs"] = sum(r["status"] == "complete" for r in report["runs"])
    report["aggregates"] = {}
    for arm in report["arms"]:
        runs = [r for r in report["runs"] if r["arm"] == arm and r["status"] == "complete"]
        demand = sum(r["metrics"]["demand"] for r in runs)
        committed = sum(r["metrics"]["committed"] for r in runs)
        report["aggregates"][arm] = {
            "replicates": len(runs),
            "potential_demand": demand,
            "committed": committed,
            "pooled_commit_fraction": committed / demand if demand else None,
            "replicate_commit_fraction": quantiles(
                [
                    r["metrics"]["commit_fraction"]
                    for r in runs
                    if r["metrics"]["commit_fraction"] is not None
                ]
            ),
        }
    temporary_csv = output / ".report.csv.tmp"
    with temporary_csv.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "id",
                "arm",
                "seed",
                "window",
                "status",
                "demand",
                "committed",
                "commit_fraction",
                "conditional_wait_mean_ms",
            ],
        )
        writer.writeheader()
        for run in report["runs"]:
            metrics = run.get("metrics", {})
            writer.writerow(
                {
                    **{key: run[key] for key in ("id", "arm", "seed", "window", "status")},
                    **{key: metrics.get(key) for key in ("demand", "committed", "commit_fraction")},
                    "conditional_wait_mean_ms": metrics.get(
                        "request_to_pickup_ms_conditional", {}
                    ).get("mean"),
                }
            )
    temporary_csv.replace(output / "report.csv")
    # Publish the final status after both exports are available.
    write_json(output / "report.json", report)
    return report
