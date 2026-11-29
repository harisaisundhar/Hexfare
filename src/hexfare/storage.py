"""Atomic JSON receipts shared by CLI and experiment orchestration."""

import os
import tempfile
from pathlib import Path

from hexfare.sim.trace import canonical


def write_json(path, value):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".receipt-", dir=target.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
