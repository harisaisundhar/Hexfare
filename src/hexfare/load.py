"""Local open-loop smoke generator, with explicit intended-operation accounting.

This single-process baseline is deliberately not a 10K-driver capacity claim.
It measures real sockets, intended-time responses, and generator lateness.
"""

import asyncio
import gc
import json
import platform
import time
import uuid
from collections import Counter
from contextlib import suppress
from math import ceil, cos, sin
from pathlib import Path

from hexfare.core.events import Accept, Complete, Ping, Register, Ride, encode_event
from hexfare.provenance import provenance
from hexfare.sim.world import keyed


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "p50": None, "p99": None, "p999": None, "max": None}
    return {
        "count": len(ordered),
        "p50": ordered[(len(ordered) - 1) // 2],
        "p99": ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))],
        "p999": ordered[min(len(ordered) - 1, int(len(ordered) * 0.999))],
        "max": ordered[-1],
    }


class Client:
    def __init__(
        self,
        socket,
        run_id,
        identity,
        *,
        driver=False,
        trip_s=8,
        pickup=True,
        authority_fence=None,
        authority_identity=None,
    ):
        self.socket, self.run_id, self.identity = socket, run_id, identity
        self.driver, self.trip_s, self.pickup = driver, trip_s, pickup
        self.authority_fence = authority_fence
        self.authority_identity = authority_identity
        self.seen_effects = set()
        self.seen_assignments = set()
        self.session = None
        self.registered = asyncio.Event()
        self.results: dict[str, tuple[int, dict]] = {}
        self.tasks = set()
        self.reader = asyncio.create_task(self.receive())
        self.lag_us = []
        self.ping_attempts = 0
        self.ping_failures = 0
        self.next_seq = 0
        self.pending_pings = {}
        self.ping_rtt_us = []

    @classmethod
    async def connect(cls, url, identity, *, transport_pings=True, authority_fence=None, **kwargs):
        from websockets.asyncio.client import connect

        socket = await connect(
            url,
            compression=None,
            max_size=16_384,
            proxy=None,
            open_timeout=5,
            close_timeout=2,
            ping_interval=20 if transport_pings else None,
        )
        try:
            hello = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
            authority_identity = None
            if hello.get("authority_epoch") is not None:
                authority_identity = (
                    hello["shard_id"],
                    hello["placement_version"],
                    hello["authority_epoch"],
                )
                if authority_fence is not None and not authority_fence.observe(*authority_identity):
                    raise ValueError("connected to stale authority")
            client = cls(
                socket,
                hello["run_id"],
                identity,
                authority_fence=authority_fence,
                authority_identity=authority_identity,
                **kwargs,
            )
            client.server_environment = hello.get("environment")
            client.server_policy = hello.get("policy")
            return client
        except BaseException:
            await socket.close()
            raise

    async def send(self, event):
        payload = json.dumps({"schema_version": 1, "run_id": self.run_id, **encode_event(event)})
        transport = self.socket.transport
        _, high = transport.get_write_buffer_limits()
        # These clients send whole ASCII JSON frames. Below the high-water mark,
        # websockets' drain completes immediately; avoid a timeout timer per GPS tick.
        # Include the maximum frame header and mask in the conservative size check.
        if (
            self.socket.state.name == "OPEN"
            and not getattr(self.socket, "paused", True)
            and not transport.is_closing()
            and transport.get_write_buffer_size() + len(payload) + 14 < high
        ):
            await self.socket.send(payload)
        else:
            async with asyncio.timeout(2):
                await self.socket.send(payload)

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def receive(self):
        async for raw in self.socket:
            frame = json.loads(raw)
            # Gateway Hello describes the cluster, so individual authority
            # identities arrive on effects rather than on the connection.
            if self.authority_identity is None and self.authority_fence is not None:
                if frame.get("authority_epoch") is not None and not self.authority_fence.observe(
                    frame["shard_id"], frame["placement_version"], frame["authority_epoch"]
                ):
                    continue
            if self.authority_identity is not None:
                if (
                    frame.get("run_id") != self.run_id
                    or tuple(
                        frame.get(key)
                        for key in ("shard_id", "placement_version", "authority_epoch")
                    )
                    != self.authority_identity
                    or (
                        self.authority_fence is not None
                        and not self.authority_fence.observe(*self.authority_identity)
                    )
                ):
                    continue
            effect_id = frame.get("effect_id")
            key = (frame.get("shard_id"), *(effect_id or []))
            if effect_id is not None and key in self.seen_effects:
                await self.ack_effect(frame)
                continue
            data = frame.get("data", {})
            if frame["type"] == "Registered":
                self.session = data["session"]
                self.registered.set()
                if data.get("assignment_id"):
                    self.resume_assignment(data["assignment_id"], self.trip_s)
            elif frame["type"] == "Offer":
                await self.send(Accept(self.identity, self.session, data["hold_id"]))
            elif frame["type"] == "Pong":
                sent = self.pending_pings.pop(data["seq"], None)
                if sent is not None and data["applied_seq"] == data["seq"]:
                    self.ping_rtt_us.append((time.perf_counter_ns() - sent) / 1000)
            elif frame["type"] == "Assigned":
                delay = self.trip_s + (data["pickup_ms"] / 1000 if self.pickup else 0)
                self.resume_assignment(data["assignment_id"], delay)
            elif frame["type"] == "Result":
                # Pending is informational, not a terminal decision.
                if data["status"] not in {"searching", "offered"}:
                    self.results[data["request_id"]] = (time.perf_counter_ns(), data)
            if effect_id is not None:
                self.seen_effects.add(key)
                await self.ack_effect(frame)

    async def ack_effect(self, frame):
        await self.socket.send(
            json.dumps(
                {
                    "type": "AckEffect",
                    "run_id": self.run_id,
                    "shard_id": frame["shard_id"],
                    "effect_id": frame["effect_id"],
                }
            )
        )

    def resume_assignment(self, assignment_id, delay):
        if assignment_id not in self.seen_assignments:
            self.seen_assignments.add(assignment_id)
            self.spawn(self.complete_later(assignment_id, delay))

    async def complete_later(self, identity, delay):
        await asyncio.sleep(delay)
        await self.send(Complete(self.identity, self.session, identity))

    async def pings(self, lat, lon, stop_ns, moving=False, start_ns=None):
        intended = start_ns if start_ns is not None else time.perf_counter_ns()
        while intended < stop_ns:
            await asyncio.sleep(max(0, (intended - time.perf_counter_ns()) / 1e9))
            actual = time.perf_counter_ns()
            seq = self.next_seq
            self.next_seq += 1
            self.lag_us.append((actual - intended) / 1000)
            self.ping_attempts += 1
            phase = keyed(42, self.identity, "motion") * 6.283
            p_lat = lat + sin(seq / 20 + phase) * 0.0003 if moving else lat
            p_lon = lon + cos(seq / 20 + phase) * 0.0003 if moving else lon
            try:
                self.pending_pings[seq] = actual
                await self.send(Ping(self.identity, self.session, seq, p_lat, p_lon))
            except Exception:
                self.ping_failures += 1
                raise
            intended += 1_000_000_000

    async def close(self):
        await self.socket.close()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.reader.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await self.reader


async def fleet(
    url,
    count,
    *,
    pickup,
    namespace="demo",
    keepalive=False,
    stride=1,
    offset=0,
    transport_pings=True,
    ramp_per_s=None,
):
    clients = []
    ramp_epoch = time.perf_counter_ns()
    try:
        for index in range(count):
            if ramp_per_s:
                await asyncio.sleep(
                    max(0, (ramp_epoch + index * 1e9 / ramp_per_s - time.perf_counter_ns()) / 1e9)
                )
            identity = f"{namespace}:d{index:05}"
            client = await Client.connect(
                url, identity, driver=True, trip_s=8, pickup=pickup, transport_pings=transport_pings
            )
            clients.append(client)
            global_index = index * stride + offset
            lat = 40.755 + (keyed(42, global_index, "lat") - 0.5) * 0.02
            lon = -73.985 + (keyed(42, global_index, "lon") - 0.5) * 0.012
            await client.send(Register(identity, lat, lon))
            await asyncio.wait_for(client.registered.wait(), timeout=5)
            client.position = lat, lon
            if keepalive:
                client.spawn(client.pings(lat, lon, 2**63 - 1))
        return clients
    except BaseException:
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)
        raise


async def benchmark(
    url,
    drivers=100,
    rate=10,
    seconds=10,
    *,
    barrier=None,
    worker=0,
    workers=1,
    spin_us=0,
    total_drivers=None,
    freeze_warmup=False,
):
    if not (1 <= drivers <= 20_000 and 0 < rate <= 2000 and 0 < seconds <= 3600):
        raise ValueError("invalid load dimensions")
    if rate * seconds > 100_000:
        raise ValueError("smoke benchmark operation limit is 100,000")
    namespace = uuid.uuid4().hex[:12]
    if freeze_warmup and (not barrier or gc.get_freeze_count()):
        raise ValueError("warmup freezing requires a dedicated worker without pre-frozen state")
    clients = await fleet(
        url,
        drivers,
        pickup=False,
        namespace=namespace,
        keepalive=bool(barrier),
        stride=workers,
        offset=worker,
        transport_pings=False,
        ramp_per_s=500 / workers,
    )
    rider = None
    jobs = []
    operations = []
    frozen = 0
    try:
        rider_id = f"{namespace}:rider"
        rider = await Client.connect(url, rider_id, transport_pings=False)
        if any(c.run_id != rider.run_id for c in clients):
            raise ValueError("authority restarted during fleet setup")
        if barrier:
            if freeze_warmup:
                gc.collect()
                gc.freeze()
                frozen = gc.get_freeze_count()
            Path(f"{barrier}.{worker}.ready").touch()
            deadline = time.monotonic() + 180
            while not Path(barrier).exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("benchmark start barrier timed out")
                await asyncio.sleep(0.02)
            epoch = int(Path(barrier).read_text())
            await asyncio.sleep(max(0, (epoch - time.perf_counter_ns() - 500_000_000) / 1e9))
            for c in clients:
                for task in tuple(c.tasks):
                    task.cancel()
                await asyncio.gather(*c.tasks, return_exceptions=True)
                c.lag_us.clear()
                c.ping_attempts = c.ping_failures = 0
                c.pending_pings.clear()
                c.ping_rtt_us.clear()
        else:
            epoch = time.perf_counter_ns() + 100_000_000
        stop = epoch + int(seconds * 1e9)
        total_drivers = total_drivers or drivers * workers
        starts = [
            epoch + (i * workers + worker) * 1_000_000_000 // total_drivers for i in range(drivers)
        ]
        expected_pings = sum(max(0, ceil((stop - start) / 1e9)) for start in starts)
        jobs = [
            asyncio.create_task(c.pings(*c.position, stop, start_ns=start))
            for c, start in zip(clients, starts, strict=True)
        ]
        operations = [
            {
                "request_id": f"{namespace}:r{i:08}",
                "intended_ns": epoch + round((i * workers + worker) * 1e9 / (rate * workers)),
                "status": "unsent",
            }
            for i in range(len(range(worker, int(rate * workers * seconds), workers)))
        ]
        for operation in operations:
            intended = operation["intended_ns"]
            await asyncio.sleep(max(0, (intended - time.perf_counter_ns() - spin_us * 1000) / 1e9))
            while spin_us and time.perf_counter_ns() < intended:
                pass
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
        deadline = stop + 6_000_000_000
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
        # Include acknowledgements for the final measured ticks without extending arrivals.
        ack_deadline = time.perf_counter_ns() + 2_000_000_000
        while any(c.pending_pings for c in clients) and time.perf_counter_ns() < ack_deadline:
            await asyncio.sleep(0.01)
        # All workers finish observing before any closes its fleet or builds a report.
        await asyncio.sleep(max(0, (deadline - time.perf_counter_ns()) / 1e9))
        generator_failed |= any(c.reader.done() for c in clients) or rider.reader.done()
        attempted_pings = sum(c.ping_attempts for c in clients)
        failed_pings = sum(c.ping_failures for c in clients)
        for operation in operations:
            outcome = rider.results.get(operation["request_id"])
            if outcome and outcome[0] <= deadline:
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
            and lag_stats["p99"] <= min(50_000, 100_000 / (rate * workers))
            and driver_lag["p99"] is not None
            and driver_lag["p99"] <= 50_000
        )
        return {
            "schema_version": 1,
            "kind": "single_process_loopback_smoke",
            "environment": provenance(),
            "run_id": rider.run_id,
            "server_environment": rider.server_environment,
            "server_policy": rider.server_policy,
            "worker": worker,
            "spin_us": spin_us,
            "connection_ramp_per_s": 500 / workers,
            "gc_mode": "freeze_warmup" if freeze_warmup else "default",
            "transport_ping_interval": None,
            "frozen_objects": frozen,
            "observation_deadline_ns": deadline,
            "event_loop": type(asyncio.get_running_loop()).__module__,
            "workers": workers,
            "epoch_ns": epoch,
            "driver_schedule_lag_histogram_us": dict(
                Counter(ceil(v) for c in clients for v in c.lag_us)
            ),
            "driver_send_to_ack_histogram_us": dict(
                Counter(ceil(v) for c in clients for v in c.ping_rtt_us)
            ),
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
            "generator_transport_healthy": not generator_failed
            and failed_pings == 0
            and attempted_pings == expected_pings
            and attempted_requests == total,
            "lag_budget_us": {"rider": min(50_000, 100_000 / (rate * workers)), "driver": 50_000},
            "schedule_lag_us": lag_stats,
            "driver_schedule_lag_us": driver_lag,
            "driver_acknowledged": sum(len(c.ping_rtt_us) for c in clients),
            "driver_send_to_ack_us": percentiles([v for c in clients for v in c.ping_rtt_us]),
            "terminal_latency_us": percentiles(latency),
            "response_slo_fraction": on_time / total if total else 0,
            "commitment_fraction": counts["successful"] / total if total else 0,
            "achieved_assignments_per_s": counts["successful"] / seconds,
            "matching_gate_passed": generator_valid
            and bool(total)
            and counts["successful"] / total >= 0.99
            and on_time / total >= 0.99
            and percentiles(latency)["p99"] <= 50000,
            "operations": operations,
        }
    finally:
        if frozen:
            gc.unfreeze()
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
