"""Loopback WebSocket front door for durable shard worker processes."""

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field

from hexfare.cluster.ledger import Fenced, Ledger
from hexfare.cluster.lock import GatewayLock
from hexfare.cluster.ownership import ShardMap
from hexfare.cluster.worker import Worker
from hexfare.core.events import Accept, Cancel, Complete, Disconnect, Ping, Register, Ride
from hexfare.geo.index import validate_position
from hexfare.server.codec import decode_client


@dataclass(eq=False)
class ClientRoute:
    socket: object
    role: str | None = None
    identity: str | None = None
    session: int | None = None
    outbox: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=64))
    effects_sent: set = field(default_factory=set)


class Gateway:
    def __init__(self, ledger_path, members: tuple[str, ...]):
        self.ledger_path = ledger_path
        self.lock = GatewayLock(ledger_path)
        self.ledger = Ledger(ledger_path)
        self.map = ShardMap(1, members)
        self.ledger.pin_members(self.map.members)
        self.run_id = uuid.uuid4().hex
        self.workers = {
            shard: Worker(
                ledger_path,
                shard,
                self._effects,
                node=(self.ledger.placement(shard) or (1, shard))[1],
            )
            for shard in self.map.members
        }
        self.routes: dict[tuple[str, str], ClientRoute] = {}
        self.connections: set[ClientRoute] = set()
        self.tasks: set[asyncio.Task] = set()
        self.dispatch_lock = asyncio.Lock()
        self.closing = False

    async def start(self):
        try:
            self.lock.acquire()
            for worker in self.workers.values():
                await worker.start()
            self._spawn(self._supervise())
        except BaseException:
            await self.close()
            raise

    async def _supervise(self):
        while not self.closing:
            await asyncio.sleep(0.25)
            for shard, worker in tuple(self.workers.items()):
                placement = self.ledger.placement(shard)
                moved = placement is not None and placement[1] != worker.node
                if worker.process is None or (worker.process.is_alive() and not moved):
                    continue
                async with self.dispatch_lock:
                    if self.closing:
                        return
                    for (role, identity), route in tuple(self.routes.items()):
                        if role == "driver" and self.map.owner("driver", identity) == shard:
                            self._spawn(route.socket.close(code=1012, reason="shard restarted"))
                    await worker.close()
                    replacement = Worker(
                        self.ledger_path, shard, self._effects, node=(placement or (1, shard))[1]
                    )
                    self.workers[shard] = replacement
                    try:
                        await replacement.start()
                    except (RuntimeError, TimeoutError, OSError):
                        await replacement.close()

    def _send(self, route: ClientRoute, payload):
        if route.outbox.full():
            self._spawn(route.socket.close(code=1013, reason="slow consumer"))
        else:
            route.outbox.put_nowait(payload)

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def _effects(self, worker: Worker, effects):
        if self.workers.get(worker.shard) is not worker:
            return
        for effect in effects:
            if (
                effect["kind"] == "Result"
                and effect["data"].get("reason") == "unknown_request"
                and self.ledger.retry_cancelled(effect["data"]["request_id"])
            ):
                effect = {**effect, "data": {**effect["data"], "status": "cancelled"}}
            if effect["kind"] == "Result" and effect["data"].get("status") in {
                "no_supply",
                "unavailable",
            }:
                self._spawn(self._retry_global(worker, effect))
                continue
            self._deliver(worker, effect)

    async def _retry_global(self, worker, effect):
        request_id = effect["data"]["request_id"]
        async with self.dispatch_lock:
            if self.ledger.executor(request_id) != worker.shard:
                return
            if self.ledger.retry_cancelled(request_id):
                self._deliver(worker, {**effect, "data": {**effect["data"], "status": "cancelled"}})
                return
            state = self.ledger.retry_state(request_id)
            if state is None:
                self._deliver(worker, effect)
                return
            deadline, visited = state
            remaining = [s for s in self.map.members if s not in {*visited, worker.shard}]
            if not remaining or time.monotonic_ns() >= deadline:
                self._deliver(worker, effect)
                return
            try:
                proof = await worker.call("retired", request_id=request_id)
                if not proof["retired"]:
                    return
                payload = self.ledger.request_payload(request_id)
                candidates = await asyncio.gather(
                    *(self.workers[s].candidate(payload["lat"], payload["lon"]) for s in remaining)
                )
                ranked = sorted(
                    (candidate[0], candidate[1], s)
                    for s, candidate in zip(remaining, candidates, strict=True)
                    if candidate is not None
                )
                if not ranked:
                    self._deliver(worker, effect)
                    return
                target = ranked[0][2]
                self.ledger.move_executor(request_id, worker.shard, target)
                payload["patience_us"] = max(1, (deadline - time.monotonic_ns()) // 1000)
                await self.workers[target].command(Ride(**payload))
            except (RuntimeError, TimeoutError):
                self._deliver(
                    worker, {**effect, "data": {**effect["data"], "status": "unavailable"}}
                )

    def _deliver(self, worker, effect):
        route = self.routes.get((effect["audience"], effect["actor_id"]))
        if route is None:
            return
        effect_id = effect.get("effect_id")
        if effect_id is not None:
            key = (worker.shard, *effect_id)
            if key in route.effects_sent:
                return
            route.effects_sent.add(key)
        if effect["kind"] == "Registered":
            route.session = effect["data"]["session"]
        self._send(
            route,
            {
                "type": effect["kind"],
                "data": effect["data"],
                "effect_id": effect.get("effect_id"),
                "run_id": self.run_id,
                "shard_id": worker.shard,
                "authority_epoch": worker.epoch,
                "placement_version": worker.placement_version,
            },
        )

    async def _writer(self, route):
        while True:
            frame = await route.outbox.get()
            shard = frame.get("shard_id")
            if shard is not None:
                worker = self.workers[shard]
                if frame.get("authority_epoch") != worker.epoch:
                    continue
                try:
                    self.ledger.assert_owner(shard, worker.holder, worker.epoch)
                except Fenced:
                    continue
            await route.socket.send(json.dumps(frame, separators=(",", ":")))

    async def _dispatch(self, event, route):
        if isinstance(event, Register):
            if route.role is not None:
                raise ValueError("registration requires a new connection")
            route.role, route.identity = "driver", event.driver_id
            old = self.routes.get(("driver", event.driver_id))
            self.routes["driver", event.driver_id] = route
            if old is not None and old is not route:
                self._spawn(old.socket.close(code=1008, reason="session replaced"))
            shard = self.map.owner("driver", event.driver_id)
        elif isinstance(event, (Ping, Accept, Complete)):
            if (
                route.role != "driver"
                or route.identity != event.driver_id
                or route.session != event.session
            ):
                raise ValueError("connection driver/session mismatch")
            shard = self.map.owner("driver", event.driver_id)
        elif isinstance(event, (Ride, Cancel)):
            if route.role not in {None, "rider"} or (
                route.identity is not None and route.identity != event.rider_id
            ):
                raise ValueError("connection rider mismatch")
            route.role, route.identity = "rider", event.rider_id
            self.routes["rider", event.rider_id] = route
            if isinstance(event, Ride):
                validate_position(event.lat, event.lon)
                if not 0 < event.patience_us <= 60_000_000:
                    raise ValueError("patience must be in (0, 60 seconds]")
                coordinator, _ = self.ledger.route_request(event, self.map)
                self.ledger.begin_retry(event)
                shard = self.ledger.executor(event.request_id)
                if shard is None:
                    # Any unavailable shard invalidates a no-supply conclusion.
                    candidates = await asyncio.gather(
                        *(
                            worker.candidate(event.lat, event.lon)
                            for worker in self.workers.values()
                        )
                    )
                    ranked = sorted(
                        (cost, driver, member)
                        for member, candidate in zip(self.map.members, candidates, strict=True)
                        if candidate is not None
                        for cost, driver in [candidate]
                    )
                    shard = ranked[0][2] if ranked else coordinator
                    shard = self.ledger.bind_executor(event.request_id, shard)
            else:
                shard = self.ledger.executor(event.request_id)
                if shard is None:
                    self._send(
                        route,
                        {
                            "type": "Result",
                            "data": {
                                "request_id": event.request_id,
                                "status": "rejected",
                                "reason": "unknown_request",
                            },
                        },
                    )
                    return
                self.ledger.cancel_retry(event.request_id, event.rider_id)
        else:
            raise ValueError("unsupported client command")
        command = event
        if isinstance(event, Ride) and self.ledger.retry_cancelled(event.request_id):
            command = Cancel(event.request_id, event.rider_id)
        await self.workers[shard].command(command)
        if isinstance(event, (Register, Ride)):
            await self.workers[shard].call("pending", audience=route.role, actor_id=route.identity)

    async def handler(self, socket):
        route = ClientRoute(socket)
        self.connections.add(route)
        self._send(
            route,
            {
                "type": "Hello",
                "schema_version": 1,
                "run_id": self.run_id,
                "ephemeral": False,
                "cluster": True,
                "shards": list(self.map.members),
            },
        )
        writer = self._spawn(self._writer(route))
        try:
            async for raw in socket:
                try:
                    value = json.loads(raw)
                    if isinstance(value, dict) and value.get("type") == "AckEffect":
                        if value.get("run_id") != self.run_id or route.role is None:
                            raise ValueError("invalid acknowledgement connection")
                        shard = value.get("shard_id")
                        seq, ordinal = value.get("effect_id", (None, None))
                        if (
                            shard not in self.workers
                            or type(seq) is not int
                            or type(ordinal) is not int
                        ):
                            raise ValueError("invalid effect identity")
                        await self.workers[shard].call(
                            "ack",
                            seq=seq,
                            ordinal=ordinal,
                            audience=route.role,
                            actor_id=route.identity,
                        )
                        await self.workers[shard].call(
                            "pending", audience=route.role, actor_id=route.identity
                        )
                        continue
                    event = decode_client(raw, self.run_id)
                    async with self.dispatch_lock:
                        await self._dispatch(event, route)
                except (ValueError, TypeError, KeyError) as exc:
                    self._send(route, {"type": "Error", "data": {"code": str(exc)}})
                except (RuntimeError, TimeoutError):
                    self._send(route, {"type": "Error", "data": {"code": "shard_unavailable"}})
        finally:
            self.connections.discard(route)
            if route.role is not None:
                key = (route.role, route.identity)
                if self.routes.get(key) is route:
                    del self.routes[key]
                if route.role == "driver" and route.session is not None:
                    try:
                        async with self.dispatch_lock:
                            shard = self.map.owner("driver", route.identity)
                            await self.workers[shard].command(
                                Disconnect(route.identity, route.session)
                            )
                    except (RuntimeError, TimeoutError, ValueError):
                        pass
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)

    async def close(self):
        self.closing = True
        for route in tuple(self.connections):
            await route.socket.close()
        for worker in self.workers.values():
            await worker.close()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.ledger.close()
        self.lock.close()


async def run(ledger_path, members: tuple[str, ...], port=8787):
    from websockets.asyncio.server import serve

    gateway = Gateway(ledger_path, members)
    await gateway.start()
    try:
        async with serve(
            gateway.handler,
            "127.0.0.1",
            port,
            compression=None,
            max_size=16_384,
            max_queue=16,
            origins=[None],
        ):
            print(f"Cluster: ws://127.0.0.1:{port} ({', '.join(members)})", flush=True)
            await asyncio.Future()
    finally:
        await gateway.close()
