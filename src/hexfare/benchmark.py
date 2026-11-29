"""Supervised, synchronized process benchmark. Invalid generators never imply capacity."""

import json
import os
import platform
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from hexfare.load import benchmark, percentiles
from hexfare.provenance import provenance
from hexfare.storage import write_json


@contextmanager
def managed_authority(url, http_port, event_loop, output, case, freeze_warmup=False):
    parsed = urlparse(url)
    if parsed.scheme != "ws" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise ValueError("managed authority requires ws://127.0.0.1:PORT")
    if not http_port or not 1 <= http_port <= 65535 or http_port == parsed.port:
        raise ValueError("managed authority needs a distinct HTTP port")
    path = output / f"authority-{case}.log"
    with path.open("w") as log:
        command = [
            sys.executable,
            "-m",
            "hexfare.server.benchmark_host",
            str(parsed.port),
            str(http_port),
            event_loop,
            str(output / f"freeze-{case}") if freeze_warmup else "",
        ]
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=log,
        )
        try:
            deadline = time.monotonic() + 15
            while "Run: " not in path.read_text():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("managed authority did not start; inspect authority log")
                time.sleep(0.05)
            yield process
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def histogram_percentiles(histograms):
    from collections import Counter

    counts = Counter()
    for histogram in histograms:
        for bucket, count in histogram.items():
            counts[int(bucket)] += count
    total = sum(counts.values())
    if not total:
        return percentiles([])
    positions = {
        "p50": (total - 1) // 2,
        "p99": min(total - 1, int(total * 0.99)),
        "p999": min(total - 1, int(total * 0.999)),
        "max": total - 1,
    }
    result, seen = {"count": total}, 0
    for bucket, count in sorted(counts.items()):
        for key, position in positions.items():
            if seen <= position < seen + count:
                result[key] = bucket
        seen += count
    return result


def capacity_bracket(runs):
    valid = [r for r in runs if r["generator_valid"]]
    passing = [r["rate"] for r in valid if r["matching_gate_passed"]]
    failing = [r["rate"] for r in valid if not r["matching_gate_passed"]]
    if passing and failing and max(passing) < min(failing):
        return {"passing_rate": max(passing), "failing_rate": min(failing)}
    return None


def aggregate(rows):
    operations = [o for row in rows for o in row["operations"]]
    latencies = [
        (o["terminal_ns"] - o["intended_ns"]) / 1000 for o in operations if "terminal_ns" in o
    ]
    committed = sum(o["status"] == "successful" for o in operations)
    lag = percentiles(
        [(o["attempt_ns"] - o["intended_ns"]) / 1000 for o in operations if "attempt_ns" in o]
    )
    valid = bool(rows and operations) and all(
        r.get("generator_transport_healthy", r["generator_valid"]) for r in rows
    )
    driver_lag = histogram_percentiles(
        [r.get("driver_schedule_lag_histogram_us", {}) for r in rows]
    )
    driver_rtt = histogram_percentiles([r.get("driver_send_to_ack_histogram_us", {}) for r in rows])
    if rows and "lag_budget_us" in rows[0]:
        valid = valid and lag["p99"] is not None and lag["p99"] <= rows[0]["lag_budget_us"]["rider"]
        valid = valid and (
            driver_lag["p99"] <= 50000
            if driver_lag["count"]
            else all(
                r["driver_schedule_lag_us"]["p99"] is not None
                and r["driver_schedule_lag_us"]["p99"] <= 50000
                for r in rows
            )
        )
    if rows and "epoch_ns" in rows[0]:
        valid = valid and len({r["run_id"] for r in rows}) == 1
        valid = valid and len({r["epoch_ns"] for r in rows}) == 1
        valid = valid and all(
            r.get("server_environment")
            and r["server_environment"]["execution_hash"] == r["environment"]["execution_hash"]
            for r in rows
        )
    on_time = sum(
        "terminal_ns" in o and o["terminal_ns"] - o["intended_ns"] <= 50_000_000 for o in operations
    )
    latency_stats = percentiles(latencies)
    ticks = {
        "intended": sum(r.get("driver_ticks", {}).get("intended", 0) for r in rows),
        "attempted": sum(r.get("driver_ticks", {}).get("attempted", 0) for r in rows),
        "acknowledged": sum(r.get("driver_acknowledged", 0) for r in rows),
    }
    return {
        "generator_valid": valid,
        "schedule_lag_us": lag,
        "intended": len(operations),
        "committed": committed,
        "response_slo_fraction": on_time / len(operations) if operations else 0,
        "driver_schedule_lag_us": driver_lag,
        "driver_send_to_ack_us": driver_rtt,
        "driver_ticks": ticks,
        "commit_fraction": committed / len(operations) if operations else 0,
        "terminal_latency_us": latency_stats,
        "matching_gate_passed": valid
        and bool(operations)
        and committed / len(operations) >= 0.99
        and on_time / len(operations) >= 0.99
        and latency_stats["p99"] <= 50000
        and (not driver_lag["count"] or ticks["acknowledged"] == ticks["intended"]),
    }


def multiprocess(
    output,
    *,
    url,
    drivers=10000,
    rates=(25, 50, 100, 200, 300, 400, 500, 750, 1000),
    seconds=10,
    workers=8,
    event_loop="asyncio",
    manage_server=False,
    http_port=None,
    spin_us=0,
    warmup_seconds=10,
    freeze_warmup=False,
):
    if not 1 <= workers <= 8 or not workers <= drivers <= 20000 or not 1 <= seconds <= 60:
        raise ValueError("invalid process benchmark dimensions")
    if not rates or len(rates) > 20 or any(not 0 < r <= 2000 for r in rates):
        raise ValueError("invalid rider rates")
    if list(rates) != sorted(set(rates)) or any(r * seconds > 100000 for r in rates):
        raise ValueError("rates must increase strictly and each arm is limited to 100K requests")
    if event_loop not in {"asyncio", "uvloop"} or not 0 <= spin_us <= 2000:
        raise ValueError("invalid loop or scheduling spin budget")
    if not 1 <= warmup_seconds <= 30:
        raise ValueError("warmup must be between one and thirty seconds")
    if freeze_warmup and not manage_server:
        raise ValueError("freeze warmup requires a dedicated managed authority")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "kind": "multiprocess_loopback",
        "environment": provenance(),
        "workers": workers,
        "event_loop": event_loop,
        "fresh_authority_per_rate": manage_server,
        "spin_us": spin_us,
        "warmup_seconds": warmup_seconds,
        "connection_ramp_per_s": 500,
        "hardware": {"machine": platform.machine(), "logical_cpus": os.cpu_count()},
        "gc_mode": "freeze_warmup" if freeze_warmup else "default",
        "workload": {
            "kind": "synthetic_midtown_hotspot",
            "fleet_seed": 42,
            "fleet_center": [40.755, -73.985],
            "fleet_width_degrees": [0.02, 0.012],
            "rider_position": [40.755, -73.985],
            "trip_seconds": 8,
            "pickup_occupancy_included": False,
        },
        "transport_ping_interval": None if manage_server else "external authority policy",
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
        resources = ExitStack()
        try:
            if manage_server:
                resources.enter_context(
                    managed_authority(url, http_port, event_loop, output, case, freeze_warmup)
                )
            for worker in range(workers):
                spec = {
                    "url": url,
                    "drivers": drivers // workers + (worker < drivers % workers),
                    "rate": rate / workers,
                    "seconds": seconds,
                    "barrier": str(barrier),
                    "worker": worker,
                    "workers": workers,
                    "event_loop": event_loop,
                    "spin_us": spin_us,
                    "total_drivers": drivers,
                    "freeze_warmup": freeze_warmup,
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
            if freeze_warmup:
                control = output / f"freeze-{case}"
                control.touch()
                deadline = time.monotonic() + 30
                while not control.with_suffix(".ready").exists():
                    if time.monotonic() >= deadline:
                        raise RuntimeError("authority did not acknowledge warmup freeze")
                    time.sleep(0.05)
            temporary.write_text(str(time.perf_counter_ns() + round(warmup_seconds * 1e9)))
            temporary.replace(barrier)
            finish_deadline = time.monotonic() + warmup_seconds + seconds + 20
            for process in processes:
                process.wait(timeout=max(0, finish_deadline - time.monotonic()))
                if process.returncode:
                    raise RuntimeError("benchmark worker failed; inspect retained logs")
            rows = [
                json.loads((output / f"request-{case}-{w}.result.json").read_text())
                for w in range(workers)
            ]
            result = {"rate": rate, **aggregate(rows)}
            result["run_id"] = rows[0]["run_id"]
            result["server_environment"] = rows[0].get("server_environment")
            if freeze_warmup:
                result["freeze_receipt"] = json.loads((output / f"freeze-{case}.ready").read_text())
                if result["freeze_receipt"]["run_id"] != result["run_id"]:
                    raise ValueError("warmup freeze acknowledged by the wrong authority")
            if http_port:
                with urlopen(f"http://127.0.0.1:{http_port}/metrics", timeout=5) as response:
                    (output / f"metrics-{case}.prom").write_bytes(response.read(1000000))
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
        except KeyboardInterrupt:
            report["stop_reason"] = "interrupted; retained completed arms and worker logs"
            report["status"] = "interrupted"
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
            resources.close()
    if report["status"] == "running":
        report["status"] = "complete"
    report["capacity_bracket"] = capacity_bracket(report["runs"])
    report["valid_knee"] = (
        report["capacity_bracket"]["failing_rate"] if report["capacity_bracket"] else None
    )
    report["capacity_status"] = "bracketed" if report["capacity_bracket"] else "unestablished"
    write_json(output / "report.json", report)
    return report


if __name__ == "__main__":
    from hexfare.runtime import run

    request = Path(sys.argv[1])
    spec = json.loads(request.read_text())
    event_loop = spec.pop("event_loop", "asyncio")
    result = run(benchmark(**spec), event_loop)
    write_json(request.with_suffix(".result.json"), result)
