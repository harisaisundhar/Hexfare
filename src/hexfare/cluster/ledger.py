"""SQLite epochs and durable ingress for one machine's shard processes.

The database is a coordination authority, not a replicated database. A takeover is
explicit and increments an epoch; each write checks the current epoch in the same
transaction that appends ingress. Callers must stop serving after Fenced is raised.
"""

import json
import sqlite3
import time
from pathlib import Path

from hexfare.cluster.ownership import ShardMap
from hexfare.core.events import Ride, encode_event


class Fenced(RuntimeError):
    pass


class Ledger:
    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS epochs (
                shard TEXT PRIMARY KEY, epoch INTEGER NOT NULL, holder TEXT NOT NULL,
                config TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS placement (
                shard TEXT PRIMARY KEY, version INTEGER NOT NULL, node TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ingress (
                shard TEXT NOT NULL, seq INTEGER NOT NULL, epoch INTEGER NOT NULL,
                now_us INTEGER NOT NULL, clock_ns INTEGER NOT NULL, command TEXT NOT NULL,
                state_digest TEXT NOT NULL,
                PRIMARY KEY (shard, seq)
            );
            CREATE TABLE IF NOT EXISTS request_routes (
                request_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                coordinator TEXT NOT NULL, map_version INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS execution_routes (
                request_id TEXT PRIMARY KEY, shard TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cluster_manifest (
                id INTEGER PRIMARY KEY CHECK(id=1), members TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS outbox (
                shard TEXT NOT NULL, seq INTEGER NOT NULL, ordinal INTEGER NOT NULL,
                audience TEXT NOT NULL, actor_id TEXT NOT NULL, kind TEXT NOT NULL,
                data TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(shard,seq,ordinal)
            );
            CREATE TABLE IF NOT EXISTS retry_state (
                request_id TEXT PRIMARY KEY, deadline_ns INTEGER NOT NULL, visited TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cancelled_requests (request_id TEXT PRIMARY KEY);
            """
        )
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(ingress)")}
        epoch_columns = {row[1] for row in self.db.execute("PRAGMA table_info(epochs)")}
        if "state_digest" not in columns or "config" not in epoch_columns:
            self.db.close()
            raise RuntimeError("ledger predates verified replay; migrate from a trusted backup")

    def close(self):
        self.db.close()

    def pin_members(self, members: tuple[str, ...]):
        encoded = json.dumps(sorted(members), separators=(",", ":"))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT members FROM cluster_manifest WHERE id=1").fetchone()
            if row is None:
                self.db.execute("INSERT INTO cluster_manifest VALUES(1,?)", (encoded,))
            elif row[0] != encoded:
                raise ValueError("cluster membership changed without migration")

    def claim(self, shard: str, holder: str, config: str, node: str) -> int:
        """Explicit takeover; never automatically steals an apparently idle shard."""
        if not shard or not holder or not config or not node:
            raise ValueError("shard, holder, configuration and node are required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            placement = self.db.execute(
                "SELECT version,node FROM placement WHERE shard=?", (shard,)
            ).fetchone()
            if placement is None:
                self.db.execute("INSERT INTO placement VALUES(?,?,?)", (shard, 1, node))
            elif placement[1] != node:
                raise Fenced(f"shard {shard} belongs to node {placement[1]}")
            row = self.db.execute(
                "SELECT epoch,config FROM epochs WHERE shard=?", (shard,)
            ).fetchone()
            if row and row[1] != config:
                raise ValueError("shard configuration differs from durable history")
            epoch = row[0] + 1 if row else 1
            self.db.execute(
                "INSERT INTO epochs(shard,epoch,holder,config) VALUES(?,?,?,?) "
                "ON CONFLICT(shard) DO UPDATE SET epoch=excluded.epoch,holder=excluded.holder",
                (shard, epoch, holder, config),
            )
        return epoch

    def placement(self, shard: str) -> tuple[int, str] | None:
        return self.db.execute(
            "SELECT version,node FROM placement WHERE shard=?", (shard,)
        ).fetchone()

    def handoff(self, shard: str, *, expected_epoch: int, from_node: str, to_node: str) -> int:
        """Fence the old node and atomically publish the next placement version."""
        if not to_node or to_node == from_node:
            raise ValueError("handoff requires a distinct target node")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            placement = self.placement(shard)
            epoch = self.db.execute("SELECT epoch FROM epochs WHERE shard=?", (shard,)).fetchone()
            if placement is None or epoch is None:
                raise ValueError("unknown shard")
            if placement[1] != from_node or epoch[0] != expected_epoch:
                raise Fenced("placement or epoch changed before handoff")
            version = placement[0] + 1
            self.db.execute(
                "UPDATE placement SET version=?,node=? WHERE shard=?", (version, to_node, shard)
            )
            self.db.execute(
                "UPDATE epochs SET epoch=?,holder=? WHERE shard=?",
                (expected_epoch + 1, f"pending:{to_node}", shard),
            )
        return version

    def route_request(self, request, shard_map: ShardMap) -> tuple[str, int]:
        """Pin a request to its first coordinator across retries and map changes."""
        if not isinstance(request, Ride):
            raise TypeError("only Ride commands can create request routes")
        payload = json.dumps(encode_event(request), sort_keys=True, separators=(",", ":"))
        request_id = request.request_id
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT payload,coordinator,map_version FROM request_routes WHERE request_id=?",
                (request_id,),
            ).fetchone()
            if row is not None:
                if row[0] != payload:
                    raise ValueError("request ID reused with different payload")
                return row[1], row[2]
            coordinator = shard_map.owner("request", request_id)
            self.db.execute(
                "INSERT INTO request_routes VALUES(?,?,?,?)",
                (request_id, payload, coordinator, shard_map.version),
            )
        return coordinator, shard_map.version

    def executor(self, request_id: str) -> str | None:
        row = self.db.execute(
            "SELECT shard FROM execution_routes WHERE request_id=?", (request_id,)
        ).fetchone()
        return row[0] if row else None

    def retry_state(self, request_id):
        row = self.db.execute(
            "SELECT deadline_ns,visited FROM retry_state WHERE request_id=?", (request_id,)
        ).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def cancel_retry(self, request_id, rider_id):
        payload = self.request_payload(request_id)
        if payload is None or payload["rider_id"] != rider_id:
            raise ValueError("unknown request for rider")
        self.db.execute("INSERT OR IGNORE INTO cancelled_requests VALUES(?)", (request_id,))

    def retry_cancelled(self, request_id):
        return (
            self.db.execute(
                "SELECT 1 FROM cancelled_requests WHERE request_id=?", (request_id,)
            ).fetchone()
            is not None
        )

    def begin_retry(self, request):
        self.db.execute(
            "INSERT OR IGNORE INTO retry_state VALUES(?,?,?)",
            (request.request_id, time.monotonic_ns() + request.patience_us * 1000, "[]"),
        )

    def move_executor(self, request_id, previous, target):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.executor(request_id) != previous:
                raise Fenced("request executor changed")
            deadline, visited = self.retry_state(request_id)
            if previous not in visited:
                visited.append(previous)
            self.db.execute(
                "UPDATE retry_state SET visited=? WHERE request_id=?",
                (json.dumps(visited), request_id),
            )
            self.db.execute(
                "UPDATE execution_routes SET shard=? WHERE request_id=?", (target, request_id)
            )

    def request_payload(self, request_id):
        row = self.db.execute(
            "SELECT payload FROM request_routes WHERE request_id=?", (request_id,)
        ).fetchone()
        return json.loads(row[0])["data"] if row else None

    def bind_executor(self, request_id: str, shard: str) -> str:
        """Fix the sole driver-owner executor before forwarding a Ride."""
        if not shard:
            raise ValueError("executor shard is required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if (
                self.db.execute(
                    "SELECT 1 FROM request_routes WHERE request_id=?", (request_id,)
                ).fetchone()
                is None
            ):
                raise ValueError("request must be routed before executor binding")
            row = self.db.execute(
                "SELECT shard FROM execution_routes WHERE request_id=?", (request_id,)
            ).fetchone()
            if row is not None:
                return row[0]
            self.db.execute("INSERT INTO execution_routes VALUES(?,?)", (request_id, shard))
        return shard

    def assert_owner(self, shard: str, holder: str, epoch: int):
        row = self.db.execute("SELECT epoch,holder FROM epochs WHERE shard=?", (shard,)).fetchone()
        if row != (epoch, holder):
            raise Fenced(f"shard {shard} epoch {epoch} is no longer authoritative")

    def append(
        self, shard: str, holder: str, epoch: int, now_us: int, event, digest: str, effects=()
    ) -> int:
        payload = json.dumps(encode_event(event), sort_keys=True, separators=(",", ":"))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.assert_owner(shard, holder, epoch)
            row = self.db.execute(
                "SELECT COALESCE(MAX(seq),0)+1 FROM ingress WHERE shard=?", (shard,)
            ).fetchone()
            seq = row[0]
            self.db.execute(
                "INSERT INTO ingress VALUES(?,?,?,?,?,?,?)",
                (shard, seq, epoch, now_us, time.monotonic_ns(), payload, digest),
            )
            for ordinal, effect in enumerate(effects):
                self.db.execute(
                    "INSERT INTO outbox(shard,seq,ordinal,audience,actor_id,kind,data) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        shard,
                        seq,
                        ordinal,
                        effect.audience,
                        effect.actor_id,
                        effect.kind,
                        json.dumps(effect.data, sort_keys=True, separators=(",", ":")),
                    ),
                )
        return seq

    def pending_effects(self, shard: str, audience: str, actor_id: str):
        return [
            {"seq": seq, "ordinal": ordinal, "kind": kind, "data": json.loads(data)}
            for seq, ordinal, kind, data in self.db.execute(
                "SELECT seq,ordinal,kind,data FROM outbox "
                "WHERE shard=? AND audience=? AND actor_id=? AND acknowledged=0 "
                "ORDER BY seq,ordinal",
                (shard, audience, actor_id),
            )
        ]

    def acknowledge_effect(self, shard: str, holder: str, epoch: int, seq: int, ordinal: int):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.assert_owner(shard, holder, epoch)
            self.db.execute(
                "UPDATE outbox SET acknowledged=1 WHERE shard=? AND seq=? AND ordinal=?",
                (shard, seq, ordinal),
            )

    def history(self, shard: str):
        for seq, epoch, now_us, command, digest in self.db.execute(
            "SELECT seq,epoch,now_us,command,state_digest FROM ingress WHERE shard=? ORDER BY seq",
            (shard,),
        ):
            yield seq, epoch, now_us, json.loads(command), digest

    def elapsed_since_last_us(self, shard: str) -> int:
        row = self.db.execute(
            "SELECT clock_ns FROM ingress WHERE shard=? ORDER BY seq DESC LIMIT 1", (shard,)
        ).fetchone()
        if row is None:
            return 0
        elapsed = time.monotonic_ns() - row[0]
        if elapsed < 0:
            raise RuntimeError("monotonic clock reset; shard requires reconciliation")
        return elapsed // 1000
