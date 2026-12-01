"""Managed local authorities and bounded, explicitly diagnostic inspection.

All authority and ledger access happens on one asyncio owner thread. The HTTP
application sees JSON copies, never mutable dispatch objects or SQLite handles.
"""

import asyncio
import copy
import json
import math
import threading
import uuid
from collections import deque
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from hexfare.core.events import Ping, Register, Ride
from hexfare.core.model import Config, record
from hexfare.storage import write_json


def _now():
    return datetime.now(UTC).isoformat()


def _page(items, identity, offset=0, limit=50, **metadata):
    offset = max(0, int(offset))
    limit = max(1, min(200, int(limit)))
    return {
        "session_id": identity,
        "run_id": identity,
        "items": items[offset : offset + limit],
        "total": len(items),
        "offset": offset,
        "limit": limit,
        **metadata,
    }


def _request_matches(row, search, status):
    return (not search or str(search).lower() in json.dumps(row).lower()) and (
        not status or row.get("status") == status
    )


class Sessions:
    """Synchronous facade for the application's thread-per-request HTTP server."""

    def __init__(self, workspace):
        self.workspace = Path(workspace).resolve() / "sessions"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self._sessions = {}
        self._closed = False
        for path in self.workspace.glob("*/session.json"):
            try:
                descriptor = json.loads(path.read_text())
                if descriptor.get("status") not in {"stopped", "failed", "interrupted"}:
                    descriptor.update(
                        status="interrupted",
                        health="interrupted",
                        detail="The application stopped; start a new managed session.",
                    )
                retained = {}
                diagnostic_path = path.parent / "diagnostics.json"
                if diagnostic_path.is_file() and diagnostic_path.stat().st_size <= 16 * 1024 * 1024:
                    retained = json.loads(diagnostic_path.read_text())
                self._sessions[descriptor["id"]] = {
                    "descriptor": descriptor,
                    "history": deque(retained.get("events", [])[-2000:], maxlen=2000),
                    "frame": retained.get("frame"),
                    "final_requests": retained.get("requests", []),
                    "final_request_total": retained.get("request_total", 0),
                    "inactive": True,
                }
            except (OSError, ValueError, KeyError):
                continue
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, name="hexfare-live", daemon=True)
        self.thread.start()

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        self.loop.close()

    def _call(self, operation):
        if self._closed:
            operation.close()
            raise RuntimeError("live session manager is closed")
        return asyncio.run_coroutine_threadsafe(operation, self.loop).result(timeout=45)

    def start(self, spec):
        return self._call(self._start(dict(spec)))

    def list(self):
        return self._call(self._list())

    def get(self, identity):
        return self._call(self._read(identity, self._get))

    def requests(self, identity, search="", status="", offset=0, limit=50, **_):
        return self._call(self._read(identity, self._requests, search, status, offset, limit))

    def events(self, identity, request_id="", offset=0, limit=50, driver_id="", **_):
        return self._call(self._read(identity, self._events, request_id, offset, limit, driver_id))

    def frames(self, identity, **_):
        return self._call(self._read(identity, self._frames))

    def action(self, identity, action, payload=None):
        return self._call(self._action(identity, action, payload or {}))

    def diagnostics(self, identity):
        return self._call(self._read(identity, self._diagnostics))

    async def _read(self, identity, operation, *args):
        session = self._sessions[identity]
        async with session.setdefault("action_lock", asyncio.Lock()):
            return await operation(identity, *args)

    def close(self):
        if self._closed:
            return
        self._call(self._close_all())
        self._closed = True
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)

    def _persist(self, session):
        write_json(
            self.workspace / session["descriptor"]["id"] / "session.json", session["descriptor"]
        )

    def _note(self, session, kind, detail, **data):
        row = {
            "index": session.get("receipt", 0) + 1,
            "sequence": session.get("receipt", 0) + 1,
            "at_us": 0,
            "observed_at": _now(),
            "type": kind,
            "event": {"type": kind, "data": {"detail": detail, **data}},
            "detail": detail,
            "ordering": "coordinator observation order",
        }
        session["receipt"] = row["index"]
        session["history"].append(row)
        directory = self.workspace / session["descriptor"]["id"]
        # Rotate the whole bounded receipt window atomically; never accumulate
        # an unbounded append-only log beside the bounded in-memory deque.
        write_json(directory / "history.json", list(session["history"]))

    async def _list(self):
        return [copy.deepcopy(s["descriptor"]) for s in reversed(list(self._sessions.values()))]

    async def _start(self, spec):
        from importlib.util import find_spec

        if find_spec("websockets") is None:
            raise ValueError("Live sessions require the serve extra: uv sync --extra serve")
        if any(
            s["descriptor"]["status"] in {"starting", "running", "degraded", "recovering"}
            for s in self._sessions.values()
        ):
            raise ValueError("Stop the current live session before starting another")
        mode = spec.get("mode", "ephemeral")
        mode = {"live": "ephemeral", "single": "ephemeral", "single-authority": "ephemeral"}.get(
            mode, mode
        )
        if mode not in {"ephemeral", "durable", "cluster"}:
            raise ValueError("mode must be ephemeral, durable, or cluster")
        drivers = spec.get("drivers", 20)
        if type(drivers) is not int or not 1 <= drivers <= 200:
            raise ValueError("Managed fleet must have 1–200 drivers")
        rate = spec.get("rate", 1)
        if type(rate) not in {int, float} or not math.isfinite(rate) or not 0.1 <= rate <= 10:
            raise ValueError("Managed arrival rate must be 0.1–10 requests/second")
        policy = spec.get("policy", "greedy")
        Config(policy=policy)
        if mode != "ephemeral" and policy != "greedy":
            raise ValueError("Durable modes support greedy distance dispatch only")
        if policy == "batch" and find_spec("scipy") is None:
            raise ValueError("Batch matching requires the matching extra")
        shards = spec.get("shards", 2)
        if type(shards) is list:
            shards = len(shards)
        if type(shards) is not int or not 1 <= shards <= 8:
            raise ValueError("A local cluster must have 1–8 shards")
        identity = uuid.uuid4().hex
        directory = self.workspace / identity
        directory.mkdir()
        descriptor = {
            "id": identity,
            "session_id": identity,
            "run_id": identity,
            "title": str(spec.get("title") or f"{mode.capitalize()} session")[:160],
            "kind": "live",
            "mode": mode,
            "policy": policy,
            "status": "starting",
            "health": "starting",
            "created_at": _now(),
            "updated_at": None,
            "recording": "diagnostic",
            "persistence": "ephemeral" if mode == "ephemeral" else "local SQLite ledger",
            "drivers": drivers,
            "rate": float(rate),
            "stats": {},
            "shards": [],
            "capabilities": {
                "inspect": True,
                "requests": True,
                "events": True,
                "frames": True,
                "verify": False,
                "exact_replay": False,
                "reduce": False,
                "export": True,
                "stop": True,
                "restart": mode != "ephemeral",
                "handoff": mode == "cluster",
                "reconnect": True,
            },
            "limitations": [
                "Diagnostic inspection, not portable exact replay evidence.",
                "Synthetic socket clients use artificial supply and movement.",
                "One-machine local process recovery; no machine-loss guarantee.",
            ],
        }
        session = {
            "descriptor": descriptor,
            "history": deque(maxlen=2000),
            "directory": directory,
            "client_tasks": [],
            "connections": set(),
            "fences": {},
            "seen_effects": {},
            "receipt": 0,
            "stopping": False,
            "spec": {
                "mode": mode,
                "drivers": drivers,
                "rate": float(rate),
                "policy": policy,
                "shards": shards,
            },
            "last_shards": {},
            "action_lock": asyncio.Lock(),
        }
        self._sessions[identity] = session
        self._persist(session)
        async with session["action_lock"]:
            try:
                await self._authority(session)
                self._launch_clients(session)
                descriptor.update(status="running", health="healthy", updated_at=_now())
                self._note(
                    session,
                    "SessionStarted",
                    "Managed authority and synthetic clients started",
                    mode=mode,
                )
                session["monitor"] = asyncio.create_task(self._monitor(session))
                self._persist(session)
                return await self._get(identity)
            except BaseException as exc:
                descriptor.update(status="failed", health="failed", detail=str(exc))
                await self._stop(session, failed=True)
                raise

    async def _authority(self, session):
        from websockets.asyncio.server import serve

        from hexfare.server.host import Host

        spec = session["spec"]
        if spec["mode"] == "cluster":
            from hexfare.cluster.gateway import Gateway

            gateway = Gateway(
                session["directory"] / "authority.sqlite3",
                tuple(f"s{i}" for i in range(spec["shards"])),
            )
            session["gateway"] = gateway
            await gateway.start()
            handler = gateway.handler
            session["descriptor"]["authority_run_id"] = gateway.run_id
        else:
            if spec["mode"] == "durable":
                from hexfare.cluster.durable import DurableShard
                from hexfare.cluster.ledger import Ledger

                ledger = Ledger(session["directory"] / "authority.sqlite3")
                session["ledger"] = ledger
                actor = DurableShard(ledger, "s0", Config(policy=spec["policy"]))
                host = Host(actor)
            else:
                host = Host()
                if spec["policy"] != "greedy":
                    from hexfare.core.dispatch import Dispatcher

                    host = Host(Dispatcher(Config(policy=spec["policy"])))
            session["host"] = host
            consumer = host.spawn(host.consume())
            session["consumer"] = consumer
            handler = host.handler
            for schedule in getattr(host.actor, "pending_schedules", lambda: ())():
                host._timer(schedule)
            session["descriptor"]["authority_run_id"] = host.run_id
        server = await serve(
            handler, "127.0.0.1", 0, compression=None, max_size=16_384, origins=[None]
        )
        session["server"] = server
        session["url"] = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        session["descriptor"]["websocket"] = session["url"]

    def _launch_clients(self, session):
        session["client_tasks"] = [
            asyncio.create_task(self._driver(session, i)) for i in range(session["spec"]["drivers"])
        ]
        session["client_tasks"].append(asyncio.create_task(self._riders(session)))

    async def _driver(self, session, index):
        from hexfare.cluster.fence import AuthorityFence
        from hexfare.load import Client

        identity = f"lab:d{index:05}"
        fence = session["fences"].setdefault(identity, AuthorityFence())
        lat = 40.75 + (index % 10) * 0.00015
        lon = -73.98 + (index // 10) * 0.00015
        while not session["stopping"]:
            client = None
            try:
                client = await Client.connect(
                    session["url"],
                    identity,
                    driver=True,
                    trip_s=30,
                    pickup=False,
                    authority_fence=fence,
                )
                client.seen_effects = session["seen_effects"].setdefault(identity, set())
                session["connections"].add(client)
                await client.send(Register(identity, lat, lon))
                await asyncio.wait_for(client.registered.wait(), timeout=5)
                seq = 0
                while not client.reader.done() and not session["stopping"]:
                    await client.send(Ping(identity, client.session, seq, lat, lon))
                    seq += 1
                    await asyncio.sleep(1)
                if client.reader.done() and not client.reader.cancelled():
                    client.reader.result()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                session["descriptor"]["client_detail"] = str(exc)
            finally:
                if client:
                    session["connections"].discard(client)
                    with suppress(Exception):
                        await client.close()
            if not session["stopping"]:
                await asyncio.sleep(0.4)

    async def _riders(self, session):
        from hexfare.load import Client

        identity = "lab:rider"
        index = session.get("arrival_index", 0)
        pending = None
        while not session["stopping"]:
            client = None
            try:
                client = await Client.connect(session["url"], identity)
                session["connections"].add(client)
                while not client.reader.done() and not session["stopping"]:
                    if index >= 10_000:
                        session["descriptor"]["producer_status"] = "arrival budget reached"
                        return
                    if pending is None:
                        pending = Ride(f"lab-r{index:08}", identity, 40.75, -73.98)
                    await client.send(pending)
                    await asyncio.sleep(1 / session["spec"]["rate"])
                    if pending.request_id in client.results:
                        pending = None
                        index += 1
                        session["arrival_index"] = index
                if client.reader.done() and not client.reader.cancelled():
                    client.reader.result()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                session["descriptor"]["client_detail"] = str(exc)
            finally:
                if client:
                    session["connections"].discard(client)
                    with suppress(Exception):
                        await client.close()
            if not session["stopping"]:
                await asyncio.sleep(0.4)

    async def _monitor(self, session):
        try:
            while not session["stopping"]:
                async with session["action_lock"]:
                    if not session["stopping"]:
                        await self._refresh(session)
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            session["descriptor"].update(status="degraded", health="degraded", detail=str(exc))
            self._note(session, "MonitorFailed", str(exc))
            self._persist(session)

    async def _refresh(self, session):
        descriptor = session["descriptor"]
        if "gateway" in session:
            gateway = session["gateway"]
            shards = []
            for shard, worker in tuple(gateway.workers.items()):
                row = {
                    "shard_id": shard,
                    "node": worker.node,
                    "authority_epoch": worker.epoch,
                    "epoch": worker.epoch,
                    "placement_version": worker.placement_version,
                    "status": "unavailable",
                    "health": "unavailable",
                }
                if worker.process and worker.process.is_alive():
                    try:
                        result = await asyncio.wait_for(worker.call("inspect"), 1.5)
                        row.update(result["inspection"], status="healthy", health="healthy")
                    except (RuntimeError, TimeoutError, ValueError, OSError):
                        pass
                previous = session["last_shards"].get(shard)
                marker = (row["status"], row.get("authority_epoch"), row.get("placement_version"))
                if previous != marker:
                    self._note(
                        session,
                        "ShardObserved",
                        "Shard authority observation changed",
                        shard_id=shard,
                        node=worker.node,
                        status=row["status"],
                        authority_epoch=row.get("authority_epoch"),
                        placement_version=row.get("placement_version"),
                        sequence=row.get("sequence"),
                    )
                    session["last_shards"][shard] = marker
                shards.append(row)
            partial = any(row["status"] != "healthy" for row in shards)
            known = {
                key: sum(row.get("stats", {}).get(key, 0) for row in shards)
                for key in ("drivers", "committed", "active", "idle")
            }
            known["requests"] = gateway.ledger.db.execute(
                "SELECT count(*) FROM request_routes"
            ).fetchone()[0]
            descriptor.update(
                shards=shards,
                partial=partial,
                known_stats=known,
                stats={key: None for key in known} if partial else known,
                status="degraded" if partial else "running",
                health="degraded" if partial else "healthy",
                sequence={row["shard_id"]: row.get("sequence") for row in shards},
            )
        else:
            host = session["host"]
            consumer = session["consumer"]
            if consumer.done():
                detail = "Authority consumer stopped"
                if not consumer.cancelled() and consumer.exception():
                    detail = str(consumer.exception())
                descriptor.update(status="failed", health="failed", detail=detail)
            else:
                projection = host.projection()
                session["frame"] = projection
                descriptor.update(
                    stats=projection["stats"],
                    sequence=host.event_count,
                    health="healthy",
                    status="running",
                    partial=False,
                )
                if session["spec"]["mode"] == "durable":
                    descriptor["shards"] = [
                        {
                            "shard_id": "s0",
                            "node": host.actor.node,
                            "epoch": host.actor.epoch,
                            "authority_epoch": host.actor.epoch,
                            "placement_version": host.actor.placement_version,
                            "sequence": host.actor.next_seq - 1,
                            "status": "healthy",
                        }
                    ]
        dead = [
            t
            for t in session["client_tasks"]
            if t.done() and not t.cancelled() and t.exception() is not None
        ]
        if dead:
            descriptor.update(
                status="degraded",
                health="degraded",
                detail=f"Synthetic producer failed: {dead[0].exception()}",
            )
        descriptor["updated_at"] = _now()
        descriptor["observed_at"] = descriptor["updated_at"]
        self._persist(session)

    async def _get(self, identity):
        session = self._sessions[identity]
        if not session.get("inactive") and not session["stopping"]:
            await self._refresh(session)
        return copy.deepcopy(session["descriptor"])

    async def _worker_items(self, session, resource, cap=None, tail=False, **filters):
        result = []
        partial = False
        for shard, worker in tuple(session["gateway"].workers.items()):
            if not worker.process or not worker.process.is_alive():
                partial = True
                continue
            offset = 0
            retained = 0
            while True:
                try:
                    response = (
                        await worker.call(
                            "inspect", resource=resource, offset=offset, limit=100, **filters
                        )
                    )["inspection"]
                    if cap is not None and tail and offset == 0 and response["total"] > cap:
                        offset = response["total"] - cap
                        continue
                    if cap is not None:
                        response["items"] = response["items"][: max(0, cap - retained)]
                    for row in response["items"]:
                        row["shard_id"] = shard
                        if "assignment_id" in row:
                            row["scoped_assignment_id"] = f"{shard}:{row['assignment_id']}"
                    result.extend(response["items"])
                    retained += len(response["items"])
                    if response["next_offset"] is None or (cap is not None and retained >= cap):
                        break
                    offset = response["next_offset"]
                except (ValueError, RuntimeError, OSError, TimeoutError):
                    partial = True
                    break
        return result, partial

    async def _requests(self, identity, search, status, offset, limit):
        session = self._sessions[identity]
        if session.get("inactive"):
            rows = [
                r for r in session.get("final_requests", []) if _request_matches(r, search, status)
            ]
            return _page(
                rows,
                identity,
                offset,
                limit,
                sampled=len(session.get("final_requests", []))
                < session.get("final_request_total", 0),
                retained_total=session.get("final_request_total", 0),
                detail="Stopped session; bounded diagnostic request history",
            )
        if "gateway" in session:
            rows, partial = await self._worker_items(session, "requests")
            ledger = session["gateway"].ledger
            executors = dict(ledger.db.execute("SELECT request_id,shard FROM execution_routes"))
            order = {
                request_id: ordinal
                for ordinal, (request_id,) in enumerate(
                    ledger.db.execute("SELECT request_id FROM request_routes ORDER BY rowid")
                )
            }
            rows = [
                r
                for r in rows
                if executors.get(r["request_id"]) == r["shard_id"]
                and _request_matches(r, search, status)
            ]
            rows.sort(key=lambda r: order.get(r["request_id"], -1), reverse=True)
        else:
            rows = [
                record(r)
                for r in session["host"].actor.requests.values()
                if _request_matches(record(r), search, status)
            ]
            rows.sort(key=lambda r: (r["created_us"], r["request_id"]), reverse=True)
            partial = False
        return _page(
            rows,
            identity,
            offset,
            limit,
            partial=partial,
            total_is_partial=partial,
            observed_at=_now(),
            authority_run_id=session["descriptor"].get("authority_run_id"),
        )

    async def _event_rows(self, identity, request_id="", driver_id=""):
        session = self._sessions[identity]
        rows = copy.deepcopy(list(session["history"]))
        partial = False
        if not session.get("inactive"):
            if "gateway" in session:
                ingress, partial = await self._worker_items(
                    session, "events", cap=1000, tail=True, request_id=request_id
                )
                for row in ingress:
                    row["event_id"] = (
                        f"{row['shard_id']}:{row['authority_epoch']}:{row['sequence']}"
                    )
                    row["ordering"] = "shard-local sequence; not global time order"
                rows.extend(ingress)
            else:
                ingress = copy.deepcopy(list(session["host"].history))
                for row in ingress:
                    row["index"] = row["sequence"]
                    row["ordering"] = "authority event sequence"
                    row["authority_run_id"] = session["descriptor"].get(
                        "authority_run_id", identity
                    )
                rows.extend(ingress)
        for row in rows:
            from hexfare.lab.links import event_links

            row.update(event_links({"type": row.get("type"), "data": row}, row.get("effects", [])))
            if not row.get("event_key"):
                if row.get("ordering") == "coordinator observation order":
                    key = f"coordinator:{row['sequence']}"
                elif row.get("shard_id"):
                    key = (
                        f"shard:{row['shard_id']}:{row.get('authority_epoch', 0)}:{row['sequence']}"
                    )
                else:
                    authority = row.get("authority_run_id") or session["descriptor"].get(
                        "authority_run_id", identity
                    )
                    key = f"authority:{authority}:{row['sequence']}"
                row["event_key"] = key
            row["index"] = row["event_key"]
        if request_id:
            rows = [r for r in rows if request_id in r["request_ids"]]
        if driver_id:
            rows = [r for r in rows if driver_id in r["driver_ids"]]
        return rows, partial

    async def _events(self, identity, request_id, offset, limit, driver_id=""):
        rows, partial = await self._event_rows(identity, request_id, driver_id)
        return _page(
            rows,
            identity,
            offset,
            limit,
            partial=partial,
            diagnostic=True,
            retention="At most 2,000 authority events or the latest 1,000 events per shard",
            ordering="Coordinator receipts followed by shard-local event histories",
        )

    @staticmethod
    def _retained_events(rows, limit=2000):
        """Bound diagnostics fairly across sources without inventing global time order."""
        unique = {row["event_key"]: row for row in rows}
        if len(unique) <= limit:
            return list(unique.values())
        sources = {}
        for key, row in unique.items():
            source = (
                "coordinator"
                if row.get("ordering") == "coordinator observation order"
                else row.get("shard_id") or key.rsplit(":", 1)[0]
            )
            sources.setdefault(source, []).append(key)
        selected = set()
        while len(selected) < limit:
            for keys in sources.values():
                if keys and len(selected) < limit:
                    selected.add(keys.pop())
            if not any(sources.values()):
                break
        return [row for key, row in unique.items() if key in selected]

    async def _retain_history(self, session):
        rows, _ = await self._event_rows(session["descriptor"]["id"])
        session["history"] = deque(self._retained_events(rows), maxlen=2000)

    async def _frames(self, identity):
        session = self._sessions[identity]
        if session.get("inactive"):
            frame = session.get("frame")
        elif "gateway" not in session:
            frame = session["host"].projection()
        else:
            gateway = session["gateway"]
            cap = max(1, 500 // len(gateway.workers))
            drivers, partial = await self._worker_items(session, "drivers", cap=cap)
            requests, p2 = await self._worker_items(session, "requests", cap=cap, tail=True)
            assignments, p3 = await self._worker_items(
                session, "assignments", cap=cap, status="active"
            )
            executors = dict(
                gateway.ledger.db.execute("SELECT request_id,shard FROM execution_routes")
            )
            requests = [r for r in requests if executors.get(r["request_id"]) == r["shard_id"]]
            frame = {
                "drivers": drivers[:500],
                "requests": requests[-200:],
                "assignments": [a for a in assignments if a["status"] == "active"][:500],
                "holds": [],
                "stats": session["descriptor"]["stats"],
                "observed_us": max(
                    (s.get("observed_us", 0) for s in session["descriptor"]["shards"]), default=0
                ),
                "time_us": 0,
                "sampled": True,
                "partial": partial or p2 or p3,
                "freshness_us": 5_000_000,
                "capabilities": {"cells": False},
            }
            session["frame"] = frame
        return {
            "session_id": identity,
            "run_id": identity,
            "frame": copy.deepcopy(frame),
            "frames": [copy.deepcopy(frame)] if frame else [],
            "observed_at": session["descriptor"].get("updated_at"),
            "stale": session["descriptor"]["status"] != "running",
        }

    async def _stop_clients(self, session):
        tasks = session.get("client_tasks", [])
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        session["client_tasks"] = []

    @staticmethod
    async def _assignment_inventory(worker, status=""):
        """Follow bounded peer pages before making a recovery-retention claim."""
        records = {}
        offset = 0
        while True:
            page = (
                await worker.call(
                    "inspect", resource="assignments", status=status, offset=offset, limit=100
                )
            )["inspection"]
            records.update((row["assignment_id"], row) for row in page["items"])
            if page["next_offset"] is None:
                return records
            offset = page["next_offset"]

    async def _action(self, identity, action, payload):
        session = self._sessions[identity]
        async with session.setdefault("action_lock", asyncio.Lock()):
            return await self._action_owned(session, action, payload)

    async def _action_owned(self, session, action, payload):
        identity = session["descriptor"]["id"]
        if action == "stop":
            await self._stop(session)
            return copy.deepcopy(session["descriptor"])
        if session.get("inactive") or session["stopping"]:
            raise ValueError("Session is stopped")
        if action == "reconnect":
            await self._stop_clients(session)
            self._launch_clients(session)
            self._note(session, "FleetReconnect", "Reconnecting stable synthetic driver identities")
        elif action in {"restart", "handoff"}:
            if session["spec"]["mode"] == "ephemeral":
                raise ValueError("Ephemeral sessions do not preserve assignments across restart")
            if "gateway" in session:
                gateway = session["gateway"]
                shard = (
                    payload.get("shard_id") or payload.get("shard") or next(iter(gateway.workers))
                )
                if shard not in gateway.workers:
                    raise ValueError("Unknown shard")
                worker = gateway.workers[shard]
                previous = worker.epoch
                before = await self._assignment_inventory(worker, status="active")
                active_before = sorted(before)
                request_ids = sorted({row["request_id"] for row in before.values()})
                if action == "handoff":
                    target = str(payload.get("to_node") or payload.get("node") or f"{shard}-moved")
                    gateway.ledger.handoff(
                        shard, expected_epoch=worker.epoch, from_node=worker.node, to_node=target
                    )
                elif worker.process and worker.process.is_alive():
                    worker.process.terminate()
                self._note(
                    session,
                    "RecoveryRequested",
                    f"Managed shard {action} requested",
                    shard_id=shard,
                    authority_epoch=previous,
                    assignments=active_before,
                    scoped_assignments=[f"{shard}:{a}" for a in active_before],
                    request_ids=request_ids,
                )
                deadline = self.loop.time() + 15
                replacement = None
                while self.loop.time() < deadline:
                    replacement = gateway.workers[shard]
                    if (
                        replacement is not worker
                        and replacement.epoch
                        and replacement.epoch > previous
                    ):
                        break
                    await asyncio.sleep(0.1)
                else:
                    raise TimeoutError("Shard did not become ready after recovery")
                after = await self._assignment_inventory(replacement)
                self._note(
                    session,
                    "RecoveryObserved",
                    "Replacement authority replayed durable history",
                    shard_id=shard,
                    authority_epoch=replacement.epoch,
                    placement_version=replacement.placement_version,
                    assignments_preserved=(
                        all(a in after for a in active_before) if active_before else None
                    ),
                    assignments_checked=len(active_before),
                    retention_check=(
                        "active assignment identities checked"
                        if active_before
                        else "no active assignments before recovery"
                    ),
                    assignments=active_before,
                    scoped_assignments=[f"{shard}:{a}" for a in active_before],
                    request_ids=request_ids,
                )
            else:
                if action == "handoff":
                    raise ValueError("Handoff is available for managed cluster sessions")
                before = [
                    a.assignment_id
                    for a in session["host"].actor.assignments.values()
                    if a.status == "active"
                ]
                request_ids = sorted(
                    {session["host"].actor.assignments[a].request_id for a in before}
                )
                await self._stop_clients(session)
                await self._retain_history(session)
                session["server"].close()
                await session["server"].wait_closed()
                await session["host"].close()
                session["ledger"].close()
                await self._authority(session)
                self._launch_clients(session)
                self._note(
                    session,
                    "AuthorityRestarted",
                    "Durable authority restarted",
                    assignments=before,
                    assignments_preserved=(
                        all(a in session["host"].actor.assignments for a in before)
                        if before
                        else None
                    ),
                    assignments_checked=len(before),
                    retention_check=(
                        "active assignment identities checked"
                        if before
                        else "no active assignments before recovery"
                    ),
                    request_ids=request_ids,
                    authority_epoch=session["host"].actor.epoch,
                )
        else:
            raise ValueError("Unsupported session action")
        return await self._get(identity)

    async def _stop(self, session, failed=False):
        if session.get("inactive"):
            return
        session["stopping"] = True
        monitor = session.get("monitor")
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        await self._stop_clients(session)
        try:
            session["frame"] = (await self._frames(session["descriptor"]["id"]))["frame"]
            requests = await self._requests(session["descriptor"]["id"], "", "", 0, 200)
            session["final_requests"] = requests["items"]
            session["final_request_total"] = requests["total"]
            await self._retain_history(session)
        except Exception as exc:
            session["descriptor"]["diagnostic_warning"] = str(exc)
        if "server" in session:
            session["server"].close()
            await session["server"].wait_closed()
        if "gateway" in session:
            await session["gateway"].close()
        if "host" in session:
            await session["host"].close()
        if "ledger" in session:
            session["ledger"].close()
        session["descriptor"].update(
            status="failed" if failed else "stopped",
            health="failed" if failed else "stopped",
            stopped_at=_now(),
        )
        self._note(session, "SessionStopped", "Managed processes and connections stopped")
        session["descriptor"]["capabilities"].update(
            stop=False, restart=False, handoff=False, reconnect=False
        )
        self._persist(session)
        session["inactive"] = True
        write_json(
            self.workspace / session["descriptor"]["id"] / "diagnostics.json",
            {
                "schema_version": 1,
                "kind": "live-session-diagnostics",
                "exact_replay": False,
                "session": session["descriptor"],
                "events": list(session["history"]),
                "frame": session.get("frame"),
                "requests": session.get("final_requests", []),
                "request_total": session.get("final_request_total", 0),
            },
        )
        for key in (
            "host",
            "gateway",
            "ledger",
            "server",
            "consumer",
            "monitor",
            "connections",
            "client_tasks",
            "fences",
            "seen_effects",
        ):
            session.pop(key, None)

    async def _diagnostics(self, identity):
        session = self._sessions[identity]
        return {
            "schema_version": 1,
            "kind": "live-session-diagnostics",
            "exact_replay": False,
            "session": await self._get(identity),
            "events": self._retained_events((await self._event_rows(identity))[0]),
            "frame": (await self._frames(identity))["frame"],
            "requests": (await self._requests(identity, "", "", 0, 200))["items"],
            "limitations": session["descriptor"]["limitations"],
        }

    async def _close_all(self):
        for session in self._sessions.values():
            if not session.get("inactive"):
                await self._action(session["descriptor"]["id"], "stop", {})
