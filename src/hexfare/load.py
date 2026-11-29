"""Local open-loop smoke generator, with explicit intended-operation accounting.

This single-process baseline is deliberately not a 10K-driver capacity claim.
It measures real sockets, intended-time responses, and generator lateness.
"""

import asyncio
import json
import platform
import time
import uuid
from collections import Counter
from contextlib import suppress
from math import ceil, cos, sin

from hexfare.core.events import Accept, Complete, Ping, Register, Ride, encode_event
from hexfare.provenance import provenance
from hexfare.sim.world import keyed


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "p50": None, "p99": None, "max": None}
    return {
        "count": len(ordered),
        "p50": ordered[(len(ordered) - 1) // 2],
        "p99": ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))],
        "max": ordered[-1],
    }


class Client:
    def __init__(self, socket, run_id, identity, *, driver=False, trip_s=8, pickup=True):
        self.socket, self.run_id, self.identity = socket, run_id, identity
        self.driver, self.trip_s, self.pickup = driver, trip_s, pickup
        self.session = None
        self.registered = asyncio.Event()
        self.results: dict[str, tuple[int, dict]] = {}
        self.tasks = set()
        self.reader = asyncio.create_task(self.receive())
        self.lag_us = []
        self.ping_attempts = 0
        self.ping_failures = 0

    @classmethod
    async def connect(cls, url, identity, **kwargs):
        from websockets.asyncio.client import connect

        socket = await connect(
            url, compression=None, max_size=16_384, proxy=None, open_timeout=5, close_timeout=2
        )
        hello = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
        return cls(socket, hello["run_id"], identity, **kwargs)

    async def send(self, event):
        await asyncio.wait_for(
            self.socket.send(
                json.dumps({"schema_version": 1, "run_id": self.run_id, **encode_event(event)})
            ),
            timeout=2,
        )

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def receive(self):
        async for raw in self.socket:
            frame = json.loads(raw)
            data = frame.get("data", {})
            if frame["type"] == "Registered":
                self.session = data["session"]
                self.registered.set()
            elif frame["type"] == "Offer":
                await self.send(Accept(self.identity, self.session, data["hold_id"]))
            elif frame["type"] == "Assigned":
                delay = self.trip_s + (data["pickup_ms"] / 1000 if self.pickup else 0)
                self.spawn(self.complete_later(data["assignment_id"], delay))
            elif frame["type"] == "Result":
                # Pending is informational, not a terminal decision.
                if data["status"] not in {"searching", "offered"}:
                    self.results[data["request_id"]] = (time.perf_counter_ns(), data)

    async def complete_later(self, identity, delay):
        await asyncio.sleep(delay)
        await self.send(Complete(self.identity, self.session, identity))

    async def pings(self, lat, lon, stop_ns, moving=False, start_ns=None):
        seq, intended = 0, start_ns if start_ns is not None else time.perf_counter_ns()
        while intended < stop_ns:
            await asyncio.sleep(max(0, (intended - time.perf_counter_ns()) / 1e9))
            actual = time.perf_counter_ns()
            self.lag_us.append((actual - intended) / 1000)
            self.ping_attempts += 1
            phase = keyed(42, self.identity, "motion") * 6.283
            p_lat = lat + sin(seq / 20 + phase) * 0.0003 if moving else lat
            p_lon = lon + cos(seq / 20 + phase) * 0.0003 if moving else lon
            try:
                await self.send(Ping(self.identity, self.session, seq, p_lat, p_lon))
            except Exception:
                self.ping_failures += 1
                raise
            seq += 1
            intended += 1_000_000_000

    async def close(self):
        await self.socket.close()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.reader.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await self.reader


async def fleet(url, count, *, pickup, namespace="demo"):
    clients = []
    try:
        for index in range(count):
            identity = f"{namespace}:d{index:05}"
            client = await Client.connect(url, identity, driver=True, trip_s=8, pickup=pickup)
            clients.append(client)
            lat = 40.755 + (keyed(42, index, "lat") - 0.5) * 0.02
            lon = -73.985 + (keyed(42, index, "lon") - 0.5) * 0.012
            await client.send(Register(identity, lat, lon))
            await asyncio.wait_for(client.registered.wait(), timeout=5)
            client.position = lat, lon
        return clients
    except BaseException:
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)
        raise


async def benchmark(url, drivers=100, rate=10, seconds=10):
    if not (1 <= drivers <= 20_000 and 0 < rate <= 2000 and 0 < seconds <= 3600):
        raise ValueError("invalid load dimensions")
    if rate * seconds > 100_000:
        raise ValueError("smoke benchmark operation limit is 100,000")
    namespace = uuid.uuid4().hex[:12]
    clients = await fleet(url, drivers, pickup=False, namespace=namespace)
    rider = None
    jobs = []
    operations = []
    try:
        rider_id = f"{namespace}:rider"
        rider = await Client.connect(url, rider_id)
        epoch = time.perf_counter_ns() + 100_000_000
        stop = epoch + int(seconds * 1e9)
        starts = [epoch + i * 1_000_000_000 // drivers for i in range(drivers)]
        expected_pings = sum(max(0, ceil((stop - start) / 1e9)) for start in starts)
        jobs = [
            asyncio.create_task(c.pings(*c.position, stop, start_ns=start))
            for c, start in zip(clients, starts, strict=True)
        ]
        operations = [
            {
                "request_id": f"{namespace}:r{i:08}",
                "intended_ns": epoch + round(i * 1e9 / rate),
                "status": "unsent",
            }
            for i in range(int(rate * seconds))
        ]
        for operation in operations:
            intended = operation["intended_ns"]
            await asyncio.sleep(max(0, (intended - time.perf_counter_ns()) / 1e9))
            actual = time.perf_counter_ns()
            identity = operation["request_id"]
            operation.update(attempt_ns=actual, status="pending")
            try:
                await rider.send(Ride(identity, rider_id, 40.755, -73.985))
                operation["send_completed_ns"] = time.perf_counter_ns()
            except Exception:
                operation["status"] = "failed"
                break
        # Fixed bounded drain; success-only response samples are never the denominator.
        deadline = time.perf_counter_ns() + 6_000_000_000
        attempted_requests = sum("attempt_ns" in o for o in operations)
        while len(rider.results) < attempted_requests and time.perf_counter_ns() < deadline:
            await asyncio.sleep(0.01)
        try:
            ping_results = await asyncio.wait_for(
                asyncio.gather(*jobs, return_exceptions=True),
                timeout=max(1, (stop - time.perf_counter_ns()) / 1e9 + 1),
            )
            generator_failed = any(isinstance(result, BaseException) for result in ping_results)
        except TimeoutError:
            generator_failed = True
        generator_failed |= any(c.reader.done() for c in clients) or rider.reader.done()
        attempted_pings = sum(c.ping_attempts for c in clients)
        failed_pings = sum(c.ping_failures for c in clients)
        for operation in operations:
            outcome = rider.results.get(operation["request_id"])
            if outcome:
                done, data = outcome
                operation.update(
                    terminal_ns=done,
                    domain_status=data["status"],
                    assignment_id=data.get("assignment_id"),
                    status="successful" if data["status"] == "committed" else "rejected",
                )
            else:
                if operation["status"] == "pending":
                    operation["status"] = "timed_out"
                operation["commitment_unknown"] = "attempt_ns" in operation
        lag = [(o["attempt_ns"] - o["intended_ns"]) / 1000 for o in operations if "attempt_ns" in o]
        latency = [
            (o["terminal_ns"] - o["intended_ns"]) / 1000 for o in operations if "terminal_ns" in o
        ]
        counts = Counter(o["status"] for o in operations)
        total = len(operations)
        on_time = sum(
            "terminal_ns" in o and o["terminal_ns"] - o["intended_ns"] <= 50_000_000
            for o in operations
        )
        lag_stats = percentiles(lag)
        driver_lag = percentiles([v for c in clients for v in c.lag_us])
        generator_valid = bool(
            total
            and attempted_requests == total
            and not generator_failed
            and attempted_pings == expected_pings
            and failed_pings == 0
            and lag_stats["p99"] <= 5000
            and sum(v > 20_000 for v in lag) / total <= 0.0001
            and driver_lag["p99"] is not None
            and driver_lag["p99"] <= 5000
        )
        return {
            "schema_version": 1,
            "kind": "single_process_loopback_smoke",
            "environment": provenance(),
            "run_id": rider.run_id,
            "namespace": namespace,
            "driver_ticks": {
                "intended": expected_pings,
                "attempted": attempted_pings,
                "failed": failed_pings,
            },
            "python": platform.python_version(),
            "platform": platform.platform(),
            "drivers": drivers,
            "offered_rider_rate": rate,
            "seconds": seconds,
            "supply_model": "8-second synthetic trips; pickup occupancy excluded",
            "intended": total,
            "observation_status": dict(counts),
            "domain_status": dict(Counter(o.get("domain_status", "unknown") for o in operations)),
            "generator_valid": generator_valid,
            "schedule_lag_us": lag_stats,
            "driver_schedule_lag_us": driver_lag,
            "terminal_latency_us": percentiles(latency),
            "response_slo_fraction": on_time / total if total else 0,
            "commitment_fraction": counts["successful"] / total if total else 0,
            "achieved_assignments_per_s": counts["successful"] / seconds,
            "matching_gate_passed": generator_valid
            and bool(total)
            and counts["successful"] / total >= 0.99
            and on_time / total >= 0.99,
            "operations": operations,
        }
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)
        if rider is not None:
            await rider.close()


async def demo(url, drivers):
    if not 1 <= drivers <= 1000:
        raise ValueError("demo fleet must be between 1 and 1000")
    clients = await fleet(url, drivers, pickup=True)
    rider = await Client.connect(url, "city")
    jobs = [asyncio.create_task(c.pings(*c.position, 2**63 - 1, moving=True)) for c in clients]
    try:
        index = 0
        while True:
            lat = 40.755 + (keyed(42, index, "lat") - 0.5) * 0.02
            lon = -73.985 + (keyed(42, index, "lon") - 0.5) * 0.012
            await rider.send(Ride(f"demo-{index:08}", "city", lat, lon))
            index += 1
            await asyncio.sleep(1)
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)
        await rider.close()
