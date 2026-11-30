"""SQLite epochs and durable ingress for one machine's shard processes.

The database is a coordination authority, not a replicated database. A takeover is
explicit and increments an epoch; each write checks the current epoch in the same
transaction that appends ingress. Callers must stop serving after Fenced is raised.
"""

import json
import sqlite3
import time
from pathlib import Path

from hexfare.core.events import encode_event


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
            CREATE TABLE IF NOT EXISTS ingress (
                shard TEXT NOT NULL, seq INTEGER NOT NULL, epoch INTEGER NOT NULL,
                now_us INTEGER NOT NULL, clock_ns INTEGER NOT NULL, command TEXT NOT NULL,
                state_digest TEXT NOT NULL,
                PRIMARY KEY (shard, seq)
            );
            """
        )
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(ingress)")}
        epoch_columns = {row[1] for row in self.db.execute("PRAGMA table_info(epochs)")}
        if "state_digest" not in columns or "config" not in epoch_columns:
            self.db.close()
            raise RuntimeError("ledger predates verified replay; migrate from a trusted backup")

    def close(self):
        self.db.close()

    def claim(self, shard: str, holder: str, config: str) -> int:
        """Explicit takeover; never automatically steals an apparently idle shard."""
        if not shard or not holder or not config:
            raise ValueError("shard, holder and configuration are required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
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

    def assert_owner(self, shard: str, holder: str, epoch: int):
        row = self.db.execute("SELECT epoch,holder FROM epochs WHERE shard=?", (shard,)).fetchone()
        if row != (epoch, holder):
            raise Fenced(f"shard {shard} epoch {epoch} is no longer authoritative")

    def append(self, shard: str, holder: str, epoch: int, now_us: int, event, digest: str) -> int:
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
        return seq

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
