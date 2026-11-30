"""Exclusive local gateway lease held by an OS file lock."""

import fcntl
from pathlib import Path


class GatewayLock:
    def __init__(self, ledger_path):
        self.path = Path(f"{Path(ledger_path).resolve()}.gateway.lock")
        self.file = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+")
        try:
            fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.file.close()
            self.file = None
            raise RuntimeError("another gateway holds this ledger") from exc

    def close(self):
        if self.file is not None:
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
            self.file.close()
            self.file = None
