"""Pool valid, identically configured endpoint replications without hiding invalid arms.

This estimates an exploratory SLO crossing, not a sustained or population capacity guarantee.
"""

import argparse
import hashlib
import json
from pathlib import Path

from hexfare.benchmark import aggregate, capacity_bracket, histogram_percentiles
from hexfare.load import percentiles
from hexfare.storage import write_json


def analyze(paths):
    configuration = None
    groups, arms = {}, []
    for path in map(Path, paths):
        report = json.loads((path / "report.json").read_text())
        config = {
            key: report[key]
            for key in (
                "drivers",
                "workers",
                "seconds",
                "event_loop",
                "gc_mode",
                "spin_us",
                "warmup_seconds",
                "fresh_authority_per_rate",
                "connection_ramp_per_s",
                "workload",
            )
        }
        config["source_hash"] = report["environment"]["source_hash"]
        if configuration is not None and config != configuration:
            raise ValueError("pooling requires identical configuration, window and source")
        configuration = config
        for case, run in enumerate(report["runs"]):
            rows = [
                json.loads((path / f"request-{case}-{worker}.result.json").read_text())
                for worker in range(report["workers"])
            ]
            derived = aggregate(rows)
            for key, value in derived.items():
                if run.get(key) != value:
                    raise ValueError(f"raw worker evidence disagrees with {path}: {key}")
            for row in rows:
                if row["environment"]["source_hash"] != config["source_hash"]:
                    raise ValueError("worker source changed during a replication")
                if row["server_environment"]["source_hash"] != config["source_hash"]:
                    raise ValueError("authority source differs from worker source")
            arms.append({"path": str(path), "rate": run["rate"], **derived})
            groups.setdefault(run["rate"], []).append((derived, rows))
    points = []
    for rate, cohorts in sorted(groups.items()):
        valid = [(result, rows) for result, rows in cohorts if result["generator_valid"]]
        rows = [row for _, workers in valid for row in workers]
        operations = [o for row in rows for o in row["operations"]]
        count = len(operations)
        committed = sum(o["status"] == "successful" for o in operations)
        on_time = sum(
            "terminal_ns" in o and o["terminal_ns"] - o["intended_ns"] <= 50_000_000
            for o in operations
        )
        latency = percentiles(
            [(o["terminal_ns"] - o["intended_ns"]) / 1000 for o in operations if "terminal_ns" in o]
        )
        ticks = sum(row["driver_ticks"]["intended"] for row in rows)
        acknowledgements = sum(row["driver_acknowledged"] for row in rows)
        points.append(
            {
                "rate": rate,
                "generator_valid": bool(valid),
                "valid_arms": len(valid),
                "excluded_invalid_arms": len(cohorts) - len(valid),
                "intended": count,
                "committed": committed,
                "commit_fraction": committed / count if count else None,
                "response_slo_fraction": on_time / count if count else None,
                "terminal_latency_us": latency,
                "driver_ticks": ticks,
                "driver_acknowledged": acknowledgements,
                "driver_send_to_ack_us": histogram_percentiles(
                    [row["driver_send_to_ack_histogram_us"] for row in rows]
                ),
                "matching_gate_passed": bool(count)
                and committed / count >= 0.99
                and on_time / count >= 0.99
                and latency["p99"] <= 50000
                and ticks == acknowledgements,
            }
        )
    return {
        "schema_version": 1,
        "kind": "pooled_valid_endpoint_replications",
        "configuration": configuration,
        "arms": arms,
        "pooled_points": points,
        "capacity_bracket": capacity_bracket(points),
        "method": [
            "Validate every derived per-arm metric against raw worker receipts.",
            "Exclude invalid generators explicitly; retain them in the arm ledger.",
            "Pool all intended requests only within identical rate/configuration cohorts.",
            "Recompute pooled quantiles; do not average per-arm percentiles.",
            "SLO: >=99% committed, >=99% terminal within 50ms, p99<=50ms, all GPS ticks acked.",
        ],
        "limitations": [
            "Exploratory finite samples on a shared host; no confidence interval claim.",
            "Pooling can pass while an individual arm misses; inspect the full ledger.",
            "Separate warmups and arrival windows are not one sustained long run.",
            "This is a service-target crossing, not a measured CPU saturation ceiling.",
        ],
        "analysis_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    write_json(args.out, analyze(args.paths))
