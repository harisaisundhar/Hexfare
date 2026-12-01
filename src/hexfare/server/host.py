"""One ingress consumer. Network writers never run inside domain transitions."""

import asyncio
import gc
import json
import time
import uuid
from collections import deque
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path

from hexfare.core.dispatch import Dispatcher
from hexfare.core.effects import Schedule, Send, Solve
from hexfare.core.events import (
    BatchFailed,
    Cancel,
    Disconnect,
    Ping,
    Register,
    Ride,
    Timer,
    encode_event,
)
from hexfare.provenance import provenance
from hexfare.server.codec import decode_client
from hexfare.server.viewer import viewer_server
from hexfare.solver import solve
from hexfare.storage import write_json
from hexfare.telemetry import Histogram


@dataclass(eq=False)
class Connection:
    socket: object
    outbox: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=64))
    role: str | None = None
    identity: str | None = None
    session: int | None = None
    observer: bool = False


class Host:
    def __init__(self, actor: Dispatcher | None = None):
        self.actor = actor or Dispatcher()
        self.run_id = uuid.uuid4().hex
        self.ingress = asyncio.Queue(maxsize=4096)
        self.routes: dict[tuple[str, str], Connection] = {}
        self.observers: set[Connection] = set()
        self.connections: set[Connection] = set()
        self.tasks: set[asyncio.Task] = set()
        self.started_ns = time.monotonic_ns()
        self.base_us = getattr(self.actor, "resume_us", 0)
        self.event_count = 0
        self.history = deque(maxlen=2000)
        self.outbox_disconnects = 0
        self.handles: set = set()
        self.ingress_wait = Histogram()
        self.transition_time = Histogram()
        self.gps_ingest = Histogram()
        self.ride_to_offer = Histogram()
        self.request_started = {}
        self.environment = provenance()
        try:
            self.environment["event_loop"] = type(asyncio.get_running_loop()).__module__
        except RuntimeError:
            self.environment["event_loop"] = None
        self.environment["gc_threshold"] = gc.get_threshold()
        self.environment["gc_enabled"] = gc.isenabled()
        self.gc_pause = Histogram()

    def metrics(self):
        values = {
            "events_processed_total": ("counter", self.event_count),
            "slow_consumer_disconnects_total": ("counter", self.outbox_disconnects),
            "connections": ("gauge", len(self.connections)),
            "ingress_depth": ("gauge", self.ingress.qsize()),
            "drivers": ("gauge", len(self.actor.drivers)),
            "requests_retained": ("gauge", len(self.actor.requests)),
        }
        try:
            import resource
            import sys

            values["peak_rss_bytes"] = (
                "gauge",
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                * (1 if sys.platform == "darwin" else 1024),
            )
        except ImportError:
            pass
        lines = [
            f"# TYPE hexfare_{name} {kind}\nhexfare_{name} {value}"
            for name, (kind, value) in values.items()
        ]
        lines += [
            self.ingress_wait.prometheus("hexfare_ingress_wait_seconds"),
            self.transition_time.prometheus("hexfare_transition_seconds"),
            self.gps_ingest.prometheus("hexfare_gps_ingest_seconds"),
            self.ride_to_offer.prometheus("hexfare_ride_to_offer_seconds"),
            self.gc_pause.prometheus("hexfare_gc_pause_seconds"),
        ]
        return "\n".join(lines) + "\n"

    def now_us(self):
        return self.base_us + (time.monotonic_ns() - self.started_ns) // 1000

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def enqueue_send(self, conn: Connection, payload, *, coalesce=False, decoded_ns=None):
        if hasattr(self.actor, "epoch"):
            payload = {
                **payload,
                "run_id": self.run_id,
                "shard_id": self.actor.shard,
                "authority_epoch": self.actor.epoch,
                "placement_version": self.actor.placement_version,
            }
        if conn.outbox.full():
            if coalesce:
                # Observers receive only snapshots, so old frames can be discarded.
                conn.outbox.get_nowait()
            else:
                self.outbox_disconnects += 1
                self.spawn(conn.socket.close(code=1013, reason="slow consumer"))
                return
        conn.outbox.put_nowait((payload, decoded_ns))

    async def writer(self, conn):
        while True:
            payload, decoded_ns = await conn.outbox.get()
            if hasattr(self.actor, "epoch"):
                self.actor.ledger.assert_owner(
                    self.actor.shard, self.actor.holder, self.actor.epoch
                )
            await conn.socket.send(json.dumps(payload, separators=(",", ":")))
            if decoded_ns is not None:
                self.ride_to_offer.observe((time.monotonic_ns() - decoded_ns) / 1e9)

    async def submit(self, event, conn=None, *, decoded_ns=None):
        future = asyncio.get_running_loop().create_future()
        await self.ingress.put((event, conn, future, time.monotonic_ns(), decoded_ns))
        await future

    async def consume(self):
        processed = 0
        while True:
            event, conn, future, enqueued_ns, decoded_ns = await self.ingress.get()
            started_ns = time.monotonic_ns()
            self.ingress_wait.observe((started_ns - enqueued_ns) / 1_000_000_000)
            try:
                from hexfare.lab.links import event_links

                before_links = event_links(encode_event(event), actor=self.actor)
                effects = self.actor.step(event, self.now_us())
                if (
                    isinstance(event, Ride)
                    and decoded_ns is not None
                    and event.request_id in self.actor.requests
                ):
                    self.request_started.setdefault(event.request_id, decoded_ns)
                if conn is not None and isinstance(event, Register):
                    key = ("driver", event.driver_id)
                    old = self.routes.get(key)
                    conn.role, conn.identity = key
                    conn.session = self.actor.drivers[event.driver_id].session
                    self.routes[key] = conn
                    if old is not None and old is not conn:
                        self.spawn(old.socket.close(code=1008, reason="session replaced"))
                elif conn is not None and isinstance(event, (Ride, Cancel)):
                    conn.role, conn.identity = "rider", event.rider_id
                    self.routes["rider", event.rider_id] = conn
                self.event_count += 1
                self.history.append(
                    {
                        "sequence": self.event_count,
                        "at_us": self.actor.now_us,
                        "event": encode_event(event),
                        "effects": [{"type": type(e).__name__, "data": asdict(e)} for e in effects],
                        "request_id": getattr(event, "request_id", None),
                        **event_links(
                            encode_event(event),
                            [
                                {"data": before_links},
                                *[{"type": type(e).__name__, "data": asdict(e)} for e in effects],
                            ],
                            self.actor,
                        ),
                    }
                )
                for effect in effects:
                    if isinstance(effect, Send):
                        target = self.routes.get((effect.audience, effect.actor_id))
                        if target:
                            self.enqueue_send(
                                target,
                                {"type": effect.kind, "data": effect.data},
                                decoded_ns=self.request_started.get(effect.data["request_id"])
                                if effect.kind == "Offer"
                                else None,
                            )
                        if effect.kind == "Result" and effect.data.get("status") not in {
                            "searching",
                            "offered",
                        }:
                            self.request_started.pop(effect.data.get("request_id"), None)
                    elif isinstance(effect, Schedule):
                        self._timer(effect)
                    elif isinstance(effect, Solve):
                        self.spawn(self._solve(effect))
                if not future.done():
                    future.set_result(None)
            except (ValueError, TypeError) as exc:
                if not future.done():
                    future.set_exception(exc)
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
                raise
            finally:
                if isinstance(event, Ping) and decoded_ns is not None:
                    self.gps_ingest.observe((time.monotonic_ns() - decoded_ns) / 1e9)
                self.transition_time.observe((time.monotonic_ns() - started_ns) / 1_000_000_000)
            processed += 1
            if processed % 64 == 0:
                # Keep FIFO mutation serialized while letting network writers drain.
                await asyncio.sleep(0)

    def _timer(self, effect):
        loop = asyncio.get_running_loop()
        handle = None

        def fire():
            self.handles.discard(handle)
            self.spawn(self.submit(Timer(effect.kind, effect.identity)))

        handle = loop.call_later(max(0, (effect.at_us - self.now_us()) / 1_000_000), fire)
        self.handles.add(handle)

    async def _solve(self, job):
        try:
            result = await asyncio.to_thread(solve, job)
        except Exception as exc:
            await self.submit(BatchFailed(job.job_id, type(exc).__name__))
        else:
            await self.submit(result)

    def projection(self, limit=500):
        """A bounded inspection view; canonical snapshots remain ID sorted."""
        frame = self.actor.snapshot()
        frame.pop("internal", None)
        now = self.now_us()
        frame["observed_us"] = now
        frame["sequence"] = self.event_count
        frame["stats"] = {
            "drivers": len(self.actor.drivers),
            "requests": len(self.actor.requests),
            "committed": len(self.actor.assignments),
            "active": sum(a.status == "active" for a in self.actor.assignments.values()),
            "idle": sum(
                d.online
                and not d.hold_id
                and not d.assignment_id
                and now - d.seen_us <= self.actor.config.freshness_us
                for d in self.actor.drivers.values()
            ),
        }
        ordered = sorted(frame["requests"], key=lambda r: (r["created_us"], r["request_id"]))
        frame["requests"] = ordered[-limit:]
        assignments = sorted(
            frame["assignments"],
            key=lambda a: (a["status"] == "active", a["committed_us"], a["assignment_id"]),
        )
        frame["assignments"] = assignments[-limit:]
        frame["drivers"] = frame["drivers"][:limit]
        frame["visible_counts"] = {
            key: len(frame[key]) for key in ("drivers", "requests", "assignments")
        }
        frame["sampled"] = any(
            (
                len(self.actor.drivers) > limit,
                len(self.actor.requests) > limit,
                len(self.actor.assignments) > limit,
            )
        )
        frame["capabilities"] = {"cells": False, "exact_replay": False}
        return frame

    async def feed(self):
        while True:
            await asyncio.sleep(0.5)
            if self.observers:
                frame = self.projection()
                payload = {
                    "type": "Snapshot",
                    "run_id": self.run_id,
                    "sequence": self.event_count,
                    "data": frame,
                }
                for observer in tuple(self.observers):
                    self.enqueue_send(observer, payload, coalesce=True)

    async def handler(self, socket):
        conn = Connection(socket)
        self.connections.add(conn)
        writer = self.spawn(self.writer(conn))
        self.enqueue_send(
            conn,
            {
                "type": "Hello",
                "schema_version": 1,
                "run_id": self.run_id,
                "ephemeral": not hasattr(self.actor, "epoch"),
                "authority_epoch": getattr(self.actor, "epoch", None),
                "shard_id": getattr(self.actor, "shard", None),
                "placement_version": getattr(self.actor, "placement_version", None),
                "environment": self.environment,
                "policy": self.actor.config.policy,
            },
        )
        try:
            async for raw in socket:
                decoded_ns = time.monotonic_ns()
                try:
                    value = json.loads(raw)
                    if (
                        isinstance(value, dict)
                        and value.get("type") == "Subscribe"
                        and value.get("run_id") == self.run_id
                        and conn.role is None
                    ):
                        conn.observer = True
                        self.observers.add(conn)
                        continue
                    if conn.observer:
                        raise ValueError("observer connections cannot issue commands")
                    event = decode_client(raw, self.run_id)
                    if isinstance(event, Register):
                        if conn.role is not None:
                            raise ValueError("registration requires a new connection")
                    elif isinstance(event, (Ride, Cancel)):
                        if conn.role not in {None, "rider"} or (
                            conn.identity is not None and conn.identity != event.rider_id
                        ):
                            raise ValueError("connection actor mismatch")
                    elif (
                        conn.role != "driver"
                        or conn.identity != event.driver_id
                        or conn.session != event.session
                    ):
                        raise ValueError("connection driver/session mismatch")
                    await self.submit(event, conn, decoded_ns=decoded_ns)
                except (ValueError, TypeError, KeyError) as exc:
                    self.enqueue_send(conn, {"type": "Error", "data": {"code": str(exc)}})
        finally:
            self.observers.discard(conn)
            self.connections.discard(conn)
            if conn.role is not None:
                key = (conn.role, conn.identity)
                if self.routes.get(key) is conn:
                    del self.routes[key]
            if conn.role == "driver":
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        self.submit(Disconnect(conn.identity, conn.session)), timeout=0.5
                    )
            writer.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await writer

    async def close(self):
        for handle in self.handles:
            handle.cancel()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


async def run(
    port=8787,
    http_port=8788,
    demo_drivers=0,
    policy="greedy",
    *,
    benchmark_control=None,
    benchmark_mode=False,
    ledger_path=None,
    shard_id=None,
    node_id=None,
):
    if type(demo_drivers) is not int or not 0 <= demo_drivers <= 1000:
        raise ValueError("demo fleet must be between 1 and 1000 (or zero for serving only)")
    try:
        from websockets.asyncio.server import serve
    except ImportError as exc:
        raise RuntimeError("server requires: uv sync --extra serve") from exc
    from hexfare.core.model import Config

    ledger = None
    if ledger_path is not None:
        from hexfare.cluster.durable import DurableShard
        from hexfare.cluster.ledger import Ledger

        if shard_id is None:
            raise ValueError("durable serving requires a shard ID")
        ledger = Ledger(ledger_path)
        actor = DurableShard(ledger, shard_id, Config(policy=policy), node=node_id)
    else:
        actor = Dispatcher(Config(policy=policy))
    host = Host(actor)
    host.environment["gc_mode"] = "freeze_warmup" if benchmark_control else "default"
    host.environment["transport_ping_interval"] = None if benchmark_mode else 20
    gc_started = {}
    frozen = False

    async def freeze_at_barrier():
        nonlocal frozen
        control = Path(benchmark_control)
        while not control.exists():
            await asyncio.sleep(0.05)
        gc.collect()
        gc.freeze()
        frozen = True
        write_json(
            control.with_suffix(".ready"),
            {
                "run_id": host.run_id,
                "frozen_objects": gc.get_freeze_count(),
                "environment": host.environment,
            },
        )

    def observe_gc(phase, info):
        generation = info["generation"]
        if phase == "start":
            gc_started[generation] = time.monotonic_ns()
        elif generation in gc_started:
            host.gc_pause.observe((time.monotonic_ns() - gc_started.pop(generation)) / 1e9)

    http = (
        viewer_server(http_port, ws_port=port, metrics_provider=host.metrics)
        if http_port is not None
        else None
    )
    gc.callbacks.append(observe_gc)
    consumer = host.spawn(host.consume())
    host.spawn(host.feed())
    for schedule in getattr(actor, "pending_schedules", lambda: ())():
        host._timer(schedule)
    try:
        async with serve(
            host.handler,
            "127.0.0.1",
            port,
            compression=None,
            max_size=16_384,
            max_queue=16,
            ping_interval=None if benchmark_mode else 20,
            origins=[None]
            if http is None
            else [
                None,
                f"http://127.0.0.1:{http.server_port}",
                f"http://localhost:{http.server_port}",
            ],
        ):
            persistence = (
                "durable local ledger; assignments retained"
                if ledger is not None
                else "ephemeral; Ctrl-C ends the world"
            )
            print(
                f"WebSocket: ws://127.0.0.1:{port}\n"
                f"Inspector: {'disabled (headless)' if http is None else f'http://127.0.0.1:{http.server_port}'}\n"
                f"Run: {host.run_id} ({persistence})",
                flush=True,
            )
            producer = None
            if demo_drivers:
                from hexfare.load import demo

                producer = host.spawn(demo(f"ws://127.0.0.1:{port}", demo_drivers))

            if benchmark_control:
                host.spawn(freeze_at_barrier())
            # Unexpected actor failures terminate the host rather than leaving
            # connections waiting forever for a dead consumer.
            if producer is not None:
                done, _ = await asyncio.wait(
                    {consumer, producer}, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    await task
                if producer in done:
                    raise RuntimeError("Demo producer stopped before the authority")
            else:
                await asyncio.shield(consumer)
    finally:
        if frozen:
            gc.unfreeze()
        gc.callbacks.remove(observe_gc)
        await host.close()
        if ledger is not None:
            ledger.close()
        if http is not None:
            http.shutdown()
            http.server_close()
