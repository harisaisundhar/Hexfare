"""Paired synthetic matching comparison with shared exogenous arrivals."""

import hashlib
from dataclasses import replace

from hexfare.core.model import Config
from hexfare.sim.world import Scenario, canonical, simulate


def compare_matching(seeds: int = 3) -> dict:
    if not 1 <= seeds <= 100:
        raise ValueError("comparison seed budget must be between 1 and 100")
    rows = []
    for seed in range(seeds):
        scenario = Scenario(seed=seed, drivers=30, riders=40, duration_us=10_000_000)
        config = Config()
        pair = {}
        workload = None
        for policy in ("greedy", "batch"):
            result = simulate(scenario, replace(config, policy=policy))
            arrivals = [row for row in result["tape"] if row["event"]["type"] == "Ride"]
            workload_hash = hashlib.sha256(
                canonical([{"at_us": r["at_us"], "event": r["event"]} for r in arrivals])
            ).hexdigest()
            if workload is not None and workload_hash != workload:
                raise AssertionError("policy arms have different exogenous workload")
            workload = workload_hash
            requests = {r["request_id"]: r for r in result["final_state"]["requests"]}
            waits = [
                (a["committed_us"] - requests[a["request_id"]]["created_us"]) / 1000
                + a["pickup_ms"]
                for a in result["final_state"]["assignments"]
            ]
            pair[policy] = {
                "outcomes": result["outcomes"],
                "mean_request_to_pickup_ms": sum(waits) / len(waits) if waits else None,
                "mean_pickup_ms": result["mean_pickup_ms"],
                "trace_hash": result["trace_hash"],
            }
        rows.append(
            {
                "seed": seed,
                "scenario": result["scenario"],
                "workload_hash": workload,
                "policies": pair,
            }
        )
    return {
        "schema_version": 1,
        "experiment": "paired_synthetic_matching",
        "limitations": [
            "Haversine travel-time proxy",
            "conditional means for matched requests",
            "small exploratory replicate budget; no statistical significance claim",
        ],
        "replicates": rows,
    }
