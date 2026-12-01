"""Compatibility entry points for the shared local investigation workspace."""

import asyncio
import copy
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from hexfare.core.model import record
from hexfare.storage import write_json


class AttachedAuthority:
    """Read the CLI-owned authority only on its original asyncio loop.

    This facade deliberately cannot stop or replace the process that owns it.
    Managed recovery controls belong to sessions started from ``hexfare lab``.
    """

    def __init__(self, host, loop):
        self.host = host
        self.loop = loop
        self.initial_id = host.run_id

    def _call(self, operation):
        return asyncio.run_coroutine_threadsafe(operation, self.loop).result(timeout=10)

    def _check(self, identity):
        if identity != self.initial_id:
            raise KeyError(identity)

    async def _descriptor(self):
        host = self.host
        durable = hasattr(host.actor, "epoch")
        frame = host.projection()
        return {
            "id": host.run_id,
            "session_id": host.run_id,
            "run_id": host.run_id,
            "title": "CLI dispatch authority",
            "kind": "live",
            "mode": "durable" if durable else "ephemeral",
            "policy": host.actor.config.policy,
            "status": "running",
            "health": "running",
            "sequence": host.event_count,
            "updated_at": datetime.now(UTC).isoformat(),
            "recording": "diagnostic",
            "persistence": "local SQLite ledger" if durable else "ephemeral",
            "stats": frame["stats"],
            "shards": [],
            "capabilities": {
                "inspect": True,
                "requests": True,
                "events": True,
                "frames": True,
                "export": True,
                "verify": False,
                "exact_replay": False,
                "stop": False,
                "restart": False,
                "handoff": False,
                "reconnect": False,
            },
            "limitations": [
                "CLI-owned authority: stop it with Ctrl-C in its terminal.",
                "Start a managed session from the lab for browser recovery controls.",
                "Live observations are diagnostics, not portable exact replay evidence.",
            ],
        }

    async def _list(self):
        return [await self._descriptor()]

    def list(self):
        return self._call(self._list())

    def get(self, identity):
        self._check(identity)
        return self._call(self._descriptor())

    def start(self, spec):
        raise ValueError("This authority is CLI-owned; start hexfare lab for managed sessions")

    def action(self, identity, action, payload=None):
        self._check(identity)
        raise ValueError("This authority is CLI-owned; use its terminal to stop it")

    def _page(self, identity, items, offset, limit):
        offset, limit = max(0, int(offset)), max(1, min(200, int(limit)))
        return {
            "session_id": identity,
            "run_id": identity,
            "items": items[offset : offset + limit],
            "total": len(items),
            "offset": offset,
            "limit": limit,
            "sequence": self.host.event_count,
            "observed_us": self.host.now_us(),
            "authority_epoch": getattr(self.host.actor, "epoch", None),
        }

    async def _requests(self, identity, search, status, offset, limit):
        rows = [record(value) for value in self.host.actor.requests.values()]
        rows = [
            row
            for row in rows
            if (not search or search.lower() in row["request_id"].lower())
            and (not status or row["status"] == status)
        ]
        rows.sort(key=lambda row: (row["created_us"], row["request_id"]), reverse=True)
        return self._page(identity, rows, offset, limit)

    def requests(self, identity, search="", status="", offset=0, limit=50, **_):
        self._check(identity)
        return self._call(self._requests(identity, search, status, offset, limit))

    async def _events(self, identity, request_id, driver_id, offset, limit):
        rows = copy.deepcopy(list(self.host.history))
        holds, assignments = {}, {}
        selected = []
        for index, row in enumerate(rows):
            request_ids, driver_ids = (
                set(row.get("request_ids", [])),
                set(row.get("driver_ids", [])),
            )
            data = row.get("event", {}).get("data", {})
            if data.get("request_id"):
                request_ids.add(data["request_id"])
            if data.get("driver_id"):
                driver_ids.add(data["driver_id"])
            if data.get("hold_id") in holds:
                request_ids.add(holds[data["hold_id"]])
            if data.get("assignment_id") in assignments:
                request_ids.add(assignments[data["assignment_id"]])
            for effect in row.get("effects") or []:
                outer = effect.get("data", {})
                body = outer.get("data", outer)
                if body.get("request_id"):
                    rid = body["request_id"]
                    request_ids.add(rid)
                    if body.get("hold_id"):
                        holds[body["hold_id"]] = rid
                    if body.get("assignment_id"):
                        assignments[body["assignment_id"]] = rid
                if body.get("driver_id"):
                    driver_ids.add(body["driver_id"])
            row.update(
                index=row.get("sequence", index),
                request_ids=sorted(request_ids),
                driver_ids=sorted(driver_ids),
                ordering="authority sequence",
            )
            if (not request_id or request_id in request_ids) and (
                not driver_id or driver_id in driver_ids
            ):
                selected.append(row)
        return self._page(identity, selected, offset, limit)

    def events(self, identity, request_id="", driver_id="", offset=0, limit=50, **_):
        self._check(identity)
        return self._call(self._events(identity, request_id, driver_id, offset, limit))

    async def _frames(self, identity):
        frame = self.host.projection()
        return {
            "run_id": identity,
            "session_id": identity,
            "frame": frame,
            "frames": [frame],
            "sequence": self.host.event_count,
            "observed_us": frame["observed_us"],
        }

    def frames(self, identity, **_):
        self._check(identity)
        return self._call(self._frames(identity))

    async def _diagnostics(self, identity):
        return {
            "schema_version": 1,
            "kind": "live-session-diagnostics",
            "exact_replay": False,
            "session": await self._descriptor(),
            "events": (await self._events(identity, "", "", 0, 200))["items"],
            "frame": self.host.projection(),
        }

    def diagnostics(self, identity):
        self._check(identity)
        return self._call(self._diagnostics(identity))

    async def _metrics(self):
        return self.host.metrics()

    def metrics(self):
        return self._call(self._metrics())

    def close(self):
        """The CLI, rather than this facade, owns the authority lifecycle."""


def viewer_server(port, ws_port=None, artifact=None, study=None, metrics_provider=None):
    """Serve the same shell for legacy callers without a second inspector UI."""
    from hexfare.lab.server import server

    temporary = tempfile.TemporaryDirectory(prefix="hexfare-inspector-")
    host = getattr(metrics_provider, "__self__", None)
    attached = None
    open_paths = []
    if host is not None and hasattr(host, "projection"):
        attached = AttachedAuthority(host, asyncio.get_running_loop())
    if artifact is not None:
        path = Path(temporary.name) / "selected.json"
        write_json(path, artifact)
        open_paths.append(path)
    if study is not None:
        open_paths.append(study)
    try:
        http = server(
            Path(temporary.name) / "workspace",
            port,
            open_paths,
            sessions_provider=attached,
            metrics_provider=attached.metrics if attached else metrics_provider,
        )
    except Exception:
        temporary.cleanup()
        raise
    close = http.server_close

    def server_close():
        close()
        temporary.cleanup()

    http.server_close = server_close
    return http


def serve_replay(path: Path, port: int, workspace="artifacts/lab"):
    """Open every supported artifact through the shared immutable import adapter."""
    from hexfare.lab.server import server

    http = server(workspace, port, (path,))
    print(
        f"Investigation workspace: http://127.0.0.1:{http.server_port} (Ctrl-C to stop)", flush=True
    )
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        http.shutdown()
        http.server_close()
