"""Supervised, synchronized process benchmark. Invalid generators never imply capacity."""

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

from hexfare.load import benchmark, percentiles
from hexfare.provenance import provenance
from hexfare.storage import write_json


def aggregate(rows):
    operations = [o for row in rows for o in row["operations"]]
    latencies = [
        (o["terminal_ns"] - o["intended_ns"]) / 1000 for o in operations if "terminal_ns" in o
    ]
    committed = sum(o["status"] == "successful" for o in operations)
    lag = percentiles(
        [(o["attempt_ns"] - o["intended_ns"]) / 1000 for o in operations if "attempt_ns" in o]
    )
    valid = all(r.get("generator_transport_healthy", r["generator_valid"]) for r in rows)
    if rows and "lag_budget_us" in rows[0]:
        valid = valid and lag["p99"] is not None and lag["p99"] <= rows[0]["lag_budget_us"]["rider"]
        valid = valid and all(
            r["driver_schedule_lag_us"]["p99"] is not None
            and r["driver_schedule_lag_us"]["p99"] <= 50000
            for r in rows
        )
    on_time = sum(
        "terminal_ns" in o and o["terminal_ns"] - o["intended_ns"] <= 50_000_000 for o in operations
    )
    return {
        "generator_valid": valid,
        "schedule_lag_us": lag,
        "intended": len(operations),
        "committed": committed,
        "commit_fraction": committed / len(operations) if operations else 0,
        "terminal_latency_us": percentiles(latencies),
        "matching_gate_passed": valid
        and bool(operations)
        and committed / len(operations) >= 0.99
        and on_time / len(operations) >= 0.99,
    }


def multiprocess(
    output,
    *,
    url,
    drivers=10000,
    rates=(25, 50, 100, 200, 300, 400, 500, 750, 1000),
    seconds=10,
    workers=8,
):
    if not 1 <= workers <= 8 or not workers <= drivers <= 20000 or not 1 <= seconds <= 60:
        raise ValueError("invalid process benchmark dimensions")
    if not rates or any(not 0 < r <= 2000 for r in rates):
        raise ValueError("invalid rider rates")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "kind": "multiprocess_loopback",
        "environment": provenance(),
        "workers": workers,
        "drivers": drivers,
        "seconds": seconds,
        "runs": [],
        "status": "running",
        "limitations": [
            "Shared host generator and authority; no independent hardware isolation.",
            "Eight-second occupied trips exclude pickup occupancy.",
            "Capacity conclusions require generator validity; short runs are exploratory.",
        ],
    }
    for case, rate in enumerate(rates):
        barrier = output / f"start-{case}"
        processes = []
        logs = []
        try:
            for worker in range(workers):
                spec = {
                    "url": url,
                    "drivers": drivers // workers + (worker < drivers % workers),
                    "rate": rate / workers,
                    "seconds": seconds,
                    "barrier": str(barrier),
                    "worker": worker,
                    "workers": workers,
                }
                request = output / f"request-{case}-{worker}.json"
                write_json(request, spec)
                log = (output / f"worker-{case}-{worker}.log").open("w")
                logs.append(log)
                processes.append(
                    subprocess.Popen(
                        [sys.executable, "-m", "hexfare.benchmark", str(request)],
                        stdout=log,
                        stderr=log,
                    )
                )
            deadline = time.monotonic() + 180
            while not all(Path(f"{barrier}.{w}.ready").exists() for w in range(workers)):
                if any(p.poll() is not None for p in processes) or time.monotonic() > deadline:
                    raise RuntimeError("worker setup failed or exceeded deadline; inspect logs")
                time.sleep(0.05)
            temporary = barrier.with_suffix(".partial")
            temporary.write_text(str(time.perf_counter_ns() + 2_000_000_000))
            temporary.replace(barrier)
            for process in processes:
                process.wait(timeout=seconds + 30)
                if process.returncode:
                    raise RuntimeError("benchmark worker failed; inspect retained logs")
            rows = [
                json.loads((output / f"request-{case}-{w}.result.json").read_text())
                for w in range(workers)
            ]
            result = {"rate": rate, **aggregate(rows)}
            report["runs"].append(result)
            write_json(output / "report.json", report)
            if not result["generator_valid"] or not result["matching_gate_passed"]:
                report["stop_reason"] = (
                    "generator_invalid" if not result["generator_valid"] else "service_gate_miss"
                )
                break
        except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as exc:
            report["stop_reason"] = str(exc)
            report["status"] = "incomplete"
            break
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            for log in logs:
                log.close()
    if report["status"] == "running":
        report["status"] = "complete"
    report["valid_knee"] = next(
        (
            r["rate"]
            for r in report["runs"]
            if r["generator_valid"] and not r["matching_gate_passed"]
        ),
        None,
    )
    write_json(output / "report.json", report)
    return report


if __name__ == "__main__":
    request = Path(sys.argv[1])
    result = asyncio.run(benchmark(**json.loads(request.read_text())))
    write_json(request.with_suffix(".result.json"), result)
