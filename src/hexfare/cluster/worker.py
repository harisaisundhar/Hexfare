"""A durable dispatcher in its own process with bounded local JSON IPC."""

import asyncio
import heapq
import json
import multiprocessing
import time
from dataclasses import asdict

from hexfare.cluster.durable import DurableShard
from hexfare.cluster.ledger import Ledger
from hexfare.core.effects import Schedule, Send
from hexfare.core.events import Disconnect, Ride, Timer, decode_event, encode_event
from hexfare.core.model import record

MAX_IPC_BYTES = 65_536


def _write(pipe, value):
    payload = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if len(payload) > MAX_IPC_BYTES:
        raise ValueError("peer frame exceeds 64 KiB")
    pipe.send_bytes(payload)


def _read(pipe):
    return json.loads(pipe.recv_bytes(MAX_IPC_BYTES))


def _inspection(actor, ledger, shard, now_us, frame):
    """Read-only RPC on the worker owner loop, with a hard transport-size bound."""
    resource = frame.get("resource", "summary")
    offset = max(0, int(frame.get("offset", 0)))
    limit = max(1, min(100, int(frame.get("limit", 50))))
    request_id = frame.get("request_id", "")
    base = {
        "shard_id": shard,
        "authority_epoch": actor.epoch,
        "placement_version": actor.placement_version,
        "sequence": actor.next_seq - 1,
        "observed_us": now_us,
    }
    if resource == "summary":
        pending = ledger.db.execute(
            "SELECT count(*) FROM outbox WHERE shard=? AND acknowledged=0", (shard,)
        ).fetchone()[0]
        return {
            **base,
            "stats": {
                "drivers": len(actor.drivers),
                "requests": len(actor.requests),
                "committed": len(actor.assignments),
                "active": sum(a.status == "active" for a in actor.assignments.values()),
                "idle": sum(
                    d.online
                    and not d.hold_id
                    and not d.assignment_id
                    and now_us - d.seen_us <= actor.config.freshness_us
                    for d in actor.drivers.values()
                ),
            },
            "pending_effects": pending,
        }
    if resource == "events":
        query = "SELECT seq,epoch,now_us,command FROM ingress WHERE shard=?"
        params = [shard]
        if request_id:
            query += (
                " AND (json_extract(command,'$.data.request_id')=? OR seq IN "
                "(SELECT seq FROM outbox WHERE shard=? AND json_extract(data,'$.request_id')=?)"
                " OR json_extract(command,'$.data.assignment_id') IN "
                "(SELECT json_extract(data,'$.assignment_id') FROM outbox WHERE shard=? "
                "AND json_extract(data,'$.request_id')=?)"
                " OR json_extract(command,'$.data.hold_id') IN "
                "(SELECT json_extract(data,'$.hold_id') FROM outbox WHERE shard=? "
                "AND json_extract(data,'$.request_id')=?)"
                " OR (json_extract(command,'$.type')='Timer' AND "
                "((json_extract(command,'$.data.kind')='request' AND "
                "json_extract(command,'$.data.identity')=?) OR "
                "(json_extract(command,'$.data.kind')='hold' AND "
                "json_extract(command,'$.data.identity') IN "
                "(SELECT json_extract(data,'$.hold_id') FROM outbox WHERE shard=? "
                "AND json_extract(data,'$.request_id')=?)))))"
            )
            params += [
                request_id,
                shard,
                request_id,
                shard,
                request_id,
                shard,
                request_id,
                request_id,
                shard,
                request_id,
            ]
        total = ledger.db.execute("SELECT count(*) FROM (" + query + ")", params).fetchone()[0]
        rows = ledger.db.execute(query + " ORDER BY seq LIMIT ? OFFSET ?", [*params, limit, offset])
        items = []
        for seq, epoch, at_us, command in rows:
            from hexfare.lab.links import event_links

            command = json.loads(command)
            data = command.get("data", {})
            hold_id = data.get("hold_id")
            if command.get("type") == "Timer" and data.get("kind") == "hold":
                hold_id = data.get("identity")
            hold_requests = {}
            if hold_id:
                offered = ledger.db.execute(
                    "SELECT json_extract(data,'$.request_id') FROM outbox WHERE shard=? "
                    "AND kind='Offer' AND json_extract(data,'$.hold_id')=? LIMIT 1",
                    (shard, hold_id),
                ).fetchone()
                if offered:
                    hold_requests[hold_id] = offered[0]
            effects = [
                {"type": kind, "data": json.loads(data), "effect_id": [seq, ordinal]}
                for ordinal, kind, data in ledger.db.execute(
                    "SELECT ordinal,kind,data FROM outbox WHERE shard=? AND seq=? ORDER BY ordinal",
                    (shard, seq),
                )
            ]
            items.append(
                {
                    "sequence": seq,
                    "index": seq,
                    "at_us": at_us,
                    "authority_epoch": epoch,
                    "shard_id": shard,
                    "event": command,
                    "effects": effects,
                    "effects_scope": "durable delivery effects only",
                    **event_links(command, effects, actor, hold_requests),
                }
            )
    else:
        if resource not in {"requests", "drivers", "assignments", "holds"}:
            raise ValueError("unsupported inspection resource")
        records = getattr(actor, resource).values()
        if resource == "requests":
            search = str(frame.get("search", "")).lower()
            status = frame.get("status", "")
            records = (
                r
                for r in records
                if (not search or search in r.request_id.lower())
                and (not status or r.status == status)
            )
            records = sorted(records, key=lambda r: (r.created_us, r.request_id))
        else:
            if frame.get("status") and resource == "assignments":
                records = (r for r in records if r.status == frame["status"])
            records = sorted(
                records,
                key=lambda r: getattr(
                    r,
                    {"drivers": "driver_id", "assignments": "assignment_id", "holds": "hold_id"}[
                        resource
                    ],
                ),
            )
        total = len(records)
        items = [record(r) for r in records[offset : offset + limit]]
    result = {**base, "items": items, "total": total, "offset": offset}
    while items and len(json.dumps(result, separators=(",", ":")).encode()) > MAX_IPC_BYTES - 512:
        items.pop()
    if total > offset and not items:
        raise ValueError("inspection item exceeds peer frame size")
    result["next_offset"] = offset + len(items) if offset + len(items) < total else None
    return result


def _worker_main(pipe, ledger_path, shard, node):
    ledger = Ledger(ledger_path)
    try:
        actor = DurableShard(ledger, shard, node=node)
        origin_ns = time.monotonic_ns()
        origin_us = actor.resume_us
        timers = []
        sequence = 0

        def now_us():
            return origin_us + (time.monotonic_ns() - origin_ns) // 1000

        def effects_of(effects):
            nonlocal sequence
            messages = []
            ordinal = 0
            for effect in effects:
                if isinstance(effect, Schedule):
                    sequence += 1
                    heapq.heappush(
                        timers,
                        (effect.at_us, sequence, effect.kind, effect.identity),
                    )
                elif isinstance(effect, Send):
                    message = asdict(effect)
                    if effect.kind in {"Offer", "Assigned", "Result", "Cancelled", "Completed"}:
                        message["effect_id"] = [actor.next_seq - 1, ordinal]
                        ordinal += 1
                    messages.append(message)
                else:
                    raise RuntimeError("cluster workers support greedy dispatch only")
            return messages

        # Connections do not survive process restart. Preserve active trips, but
        # do not offer work until each driver has explicitly re-registered.
        for driver in tuple(actor.drivers.values()):
            if driver.online:
                effects_of(actor.step(Disconnect(driver.driver_id, driver.session), now_us()))
        effects_of(actor.pending_schedules())
        _write(
            pipe,
            {
                "kind": "ready",
                "epoch": actor.epoch,
                "holder": actor.holder,
                "placement_version": actor.placement_version,
            },
        )
        while True:
            while timers and timers[0][0] <= now_us():
                _, _, kind, identity = heapq.heappop(timers)
                effects = effects_of(actor.step(Timer(kind, identity), now_us()))
                if effects:
                    _write(pipe, {"kind": "effects", "effects": effects})
            timeout = max(0, (timers[0][0] - now_us()) / 1e6) if timers else 0.5
            if not pipe.poll(min(timeout, 0.5)):
                continue
            frame = _read(pipe)
            if frame["kind"] == "stop":
                return
            rpc_id = frame["id"]
            try:
                if frame["kind"] == "inspect":
                    answer = {
                        "kind": "response",
                        "id": rpc_id,
                        "inspection": _inspection(actor, ledger, shard, now_us(), frame),
                    }
                elif frame["kind"] == "command":
                    event = decode_event(frame["event"])
                    if isinstance(event, Ride) and event.request_id in actor.requests:
                        req = actor.requests[event.request_id]
                        event = Ride(
                            event.request_id,
                            event.rider_id,
                            event.lat,
                            event.lon,
                            req.deadline_us - req.created_us,
                        )
                    expired = False
                    if isinstance(event, Ride) and event.request_id not in actor.requests:
                        deadline = ledger.retry_state(event.request_id)
                        if deadline is not None:
                            remaining = (deadline[0] - time.monotonic_ns()) // 1000
                            expired = remaining <= 0
                            event = Ride(
                                event.request_id,
                                event.rider_id,
                                event.lat,
                                event.lon,
                                max(1, remaining),
                            )
                    effects = effects_of(actor.step(event, now_us()))
                    if expired:
                        # Preserve the uncertain first-write boundary in the log,
                        # but never publish an offer beyond the coordinator deadline.
                        req = actor.requests[event.request_id]
                        effects = effects_of(
                            actor.step(
                                Timer("request", event.request_id), max(now_us(), req.deadline_us)
                            )
                        )
                    answer = {"kind": "response", "id": rpc_id, "effects": effects}
                elif frame["kind"] == "retired":
                    req = actor.requests.get(frame["request_id"])
                    retired = (
                        req is not None
                        and req.status in {"no_supply", "unavailable"}
                        and req.assignment_id is None
                        and req.hold_id is None
                    )
                    answer = {"kind": "response", "id": rpc_id, "retired": retired}
                elif frame["kind"] == "pending":
                    messages = []
                    for effect in ledger.pending_effects(
                        shard, frame["audience"], frame["actor_id"]
                    ):
                        data = effect["data"]
                        if effect["kind"] == "Offer" and data["hold_id"] not in actor.holds:
                            ledger.acknowledge_effect(
                                shard, actor.holder, actor.epoch, effect["seq"], effect["ordinal"]
                            )
                            continue
                        messages.append(
                            {
                                "audience": frame["audience"],
                                "actor_id": frame["actor_id"],
                                "kind": effect["kind"],
                                "data": data,
                                "effect_id": [effect["seq"], effect["ordinal"]],
                            }
                        )
                        if len(messages) == 32:
                            break
                    answer = {"kind": "response", "id": rpc_id, "effects": messages}
                elif frame["kind"] == "ack":
                    row = ledger.db.execute(
                        "SELECT audience,actor_id FROM outbox "
                        "WHERE shard=? AND seq=? AND ordinal=?",
                        (shard, frame["seq"], frame["ordinal"]),
                    ).fetchone()
                    if row != (frame["audience"], frame["actor_id"]):
                        raise ValueError("effect acknowledgement actor mismatch")
                    ledger.acknowledge_effect(
                        shard, actor.holder, actor.epoch, frame["seq"], frame["ordinal"]
                    )
                    answer = {"kind": "response", "id": rpc_id}
                elif frame["kind"] == "candidate":
                    candidate = actor.index.nearest(
                        frame["lat"],
                        frame["lon"],
                        actor.config.radius_m,
                        eligible=lambda identity: (
                            now_us() - actor.drivers[identity].seen_us <= actor.config.freshness_us
                        ),
                        bucket_mm=actor.config.speed_mps,
                    )
                    answer = {
                        "kind": "response",
                        "id": rpc_id,
                        "candidate": None
                        if candidate is None
                        else [round(candidate[0] / actor.config.speed_mps), candidate[1]],
                    }
                else:
                    raise ValueError("unsupported peer operation")
            except (ValueError, TypeError, KeyError) as exc:
                answer = {"kind": "response", "id": rpc_id, "error": str(exc)}
            _write(pipe, answer)
    finally:
        ledger.close()
        pipe.close()


class Worker:
    def __init__(self, ledger_path, shard, on_effects, *, node=None):
        self.ledger_path, self.shard = ledger_path, shard
        self.on_effects = on_effects
        self.node = node or shard
        self.context = multiprocessing.get_context("spawn")
        self.pipe = None
        self.process = None
        self.reader = None
        self.ready = None
        self.pending = {}
        self.sequence = 0
        self.send_lock = asyncio.Lock()
        self.capacity = asyncio.Semaphore(64)
        self.epoch = None
        self.holder = None
        self.placement_version = None

    async def start(self):
        parent, child = self.context.Pipe()
        self.pipe = parent
        self.process = self.context.Process(
            target=_worker_main, args=(child, self.ledger_path, self.shard, self.node)
        )
        self.process.start()
        child.close()
        self.ready = asyncio.get_running_loop().create_future()
        self.reader = asyncio.create_task(self._read_loop())
        await asyncio.wait_for(self.ready, 10)

    async def _read_loop(self):
        try:
            while True:
                frame = await asyncio.to_thread(_read, self.pipe)
                if frame["kind"] == "ready":
                    self.epoch = frame["epoch"]
                    self.holder = frame["holder"]
                    self.placement_version = frame["placement_version"]
                    self.ready.set_result(None)
                elif frame["kind"] == "effects":
                    self.on_effects(self, frame["effects"])
                else:
                    self.on_effects(self, frame.get("effects", []))
                    future = self.pending.pop(frame["id"], None)
                    if future is not None and not future.done():
                        future.set_result(frame)
        except (EOFError, OSError, ValueError, KeyError) as exc:
            if self.ready is not None and not self.ready.done():
                self.ready.set_exception(RuntimeError(f"shard {self.shard} failed to start: {exc}"))
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError(f"shard {self.shard} exited"))
            self.pending.clear()

    async def call(self, kind, **data):
        async with self.capacity:
            try:
                async with asyncio.timeout(5):
                    return await self._call(kind, **data)
            except TimeoutError:
                # Break blocked OS pipe operations before accepting another RPC.
                # A retry observes the durable log after the supervisor restarts it.
                if self.process is not None and self.process.is_alive():
                    self.process.terminate()
                raise

    async def _call(self, kind, **data):
        if self.process is None or not self.process.is_alive():
            raise RuntimeError(f"shard {self.shard} unavailable")
        self.sequence += 1
        rpc_id = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[rpc_id] = future
        try:
            async with self.send_lock:
                await asyncio.to_thread(_write, self.pipe, {"kind": kind, "id": rpc_id, **data})
            result = await future
            if "error" in result:
                raise ValueError(result["error"])
            return result
        finally:
            self.pending.pop(rpc_id, None)

    async def command(self, event):
        return await self.call("command", event=encode_event(event))

    async def candidate(self, lat, lon):
        return (await self.call("candidate", lat=lat, lon=lon))["candidate"]

    async def close(self):
        if self.process is not None and self.process.is_alive():
            try:
                await asyncio.wait_for(asyncio.to_thread(_write, self.pipe, {"kind": "stop"}), 1)
                await asyncio.wait_for(asyncio.to_thread(self.process.join, 2), 3)
            except (TimeoutError, OSError):
                pass
            if self.process.is_alive():
                self.process.terminate()
                await asyncio.to_thread(self.process.join, 2)
        if self.pipe is not None:
            self.pipe.close()
        if self.reader is not None:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
