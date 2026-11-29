"""One ingress consumer. Network writers never run inside domain transitions."""

import asyncio
import json
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field

from hexfare.core.dispatch import Dispatcher
from hexfare.core.effects import Schedule, Send, Solve
from hexfare.core.events import BatchFailed, Cancel, Disconnect, Register, Ride, Timer
from hexfare.server.codec import decode_client
from hexfare.server.viewer import viewer_server
from hexfare.solver import solve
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
        self.event_count = 0
        self.outbox_disconnects = 0
        self.handles: set = set()
        self.ingress_wait = Histogram()
        self.transition_time = Histogram()

    def metrics(self):
        values = {
            "events_processed_total": ("counter", self.event_count),
            "slow_consumer_disconnects_total": ("counter", self.outbox_disconnects),
            "connections": ("gauge", len(self.connections)),
            "ingress_depth": ("gauge", self.ingress.qsize()),
            "drivers": ("gauge", len(self.actor.drivers)),
            "requests_retained": ("gauge", len(self.actor.requests)),
        }
        lines = [
            f"# TYPE hexfare_{name} {kind}\nhexfare_{name} {value}"
            for name, (kind, value) in values.items()
        ]
        lines += [
            self.ingress_wait.prometheus("hexfare_ingress_wait_seconds"),
            self.transition_time.prometheus("hexfare_transition_seconds"),
        ]
        return "\n".join(lines) + "\n"

    def now_us(self):
        return (time.monotonic_ns() - self.started_ns) // 1000

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def enqueue_send(self, conn: Connection, payload, *, coalesce=False):
        if conn.outbox.full():
            if coalesce:
                # Observers receive only snapshots, so old frames can be discarded.
                conn.outbox.get_nowait()
            else:
                self.outbox_disconnects += 1
                self.spawn(conn.socket.close(code=1013, reason="slow consumer"))
                return
        conn.outbox.put_nowait(payload)

    async def writer(self, conn):
        while True:
            payload = await conn.outbox.get()
            await conn.socket.send(json.dumps(payload, separators=(",", ":")))

    async def submit(self, event, conn=None):
        future = asyncio.get_running_loop().create_future()
        await self.ingress.put((event, conn, future, time.monotonic_ns()))
        await future

    async def consume(self):
        while True:
            event, conn, future, enqueued_ns = await self.ingress.get()
            started_ns = time.monotonic_ns()
            self.ingress_wait.observe((started_ns - enqueued_ns) / 1_000_000_000)
            try:
                effects = self.actor.step(event, self.now_us())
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
                for effect in effects:
                    if isinstance(effect, Send):
                        target = self.routes.get((effect.audience, effect.actor_id))
                        if target:
                            self.enqueue_send(target, {"type": effect.kind, "data": effect.data})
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
                self.transition_time.observe((time.monotonic_ns() - started_ns) / 1_000_000_000)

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

    async def feed(self):
        while True:
            await asyncio.sleep(0.5)
            if self.observers:
                frame = self.actor.snapshot()
                frame["observed_us"] = self.now_us()
                frame.pop("internal", None)
                # Limit feed payload independently of retained domain outcomes.
                frame["requests"] = frame["requests"][-500:]
                frame["assignments"] = frame["assignments"][-500:]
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
            conn, {"type": "Hello", "schema_version": 1, "run_id": self.run_id, "ephemeral": True}
        )
        try:
            async for raw in socket:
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
                    await self.submit(event, conn)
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


async def run(port=8787, http_port=8788, demo_drivers=0, policy="greedy"):
    try:
        from websockets.asyncio.server import serve
    except ImportError as exc:
        raise RuntimeError("server requires: uv sync --extra serve") from exc
    from hexfare.core.model import Config

    host = Host(Dispatcher(Config(policy=policy)))
    http = viewer_server(http_port, ws_port=port, metrics_provider=host.metrics)
    consumer = host.spawn(host.consume())
    host.spawn(host.feed())
    try:
        async with serve(
            host.handler,
            "127.0.0.1",
            port,
            compression=None,
            max_size=16_384,
            max_queue=16,
            origins=[None, f"http://127.0.0.1:{http_port}", f"http://localhost:{http_port}"],
        ):
            print(
                f"WebSocket: ws://127.0.0.1:{port}\n"
                f"Inspector: http://127.0.0.1:{http_port}\n"
                f"Run: {host.run_id} (ephemeral; Ctrl-C ends the world)",
                flush=True,
            )
            if demo_drivers:
                from hexfare.load import demo

                host.spawn(demo(f"ws://127.0.0.1:{port}", demo_drivers))
            # Unexpected actor failures terminate the host rather than leaving
            # connections waiting forever for a dead consumer.
            await asyncio.shield(consumer)
    finally:
        await host.close()
        http.shutdown()
        http.server_close()
