"""Bounded JSONL storage. Event dictionaries are decoded only when requested.

The spool rolls to a temporary file after one MiB; its compact offset index uses
eight bytes per event. Owners close tapes after publishing or exporting evidence.
"""

import hashlib
import json
import tempfile
from array import array
from collections.abc import Sequence
from pathlib import Path

MAX_TRACE_BYTES = 64 * 1024 * 1024
MAX_RECORD_BYTES = 1024 * 1024


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class TraceCapacityError(ValueError):
    """A complete record cannot fit. Never truncate it or claim a complete trace."""


class TraceTape(Sequence):
    def __init__(self, *, max_bytes=MAX_TRACE_BYTES, max_record_bytes=MAX_RECORD_BYTES):
        if not 4096 <= max_bytes <= MAX_TRACE_BYTES or not 1024 <= max_record_bytes < max_bytes:
            raise ValueError("invalid trace limits")
        self.limits = {"max_bytes": max_bytes, "max_record_bytes": max_record_bytes}
        self._stream = tempfile.SpooledTemporaryFile(
            max_size=min(1024 * 1024, max_bytes), mode="w+b"
        )
        self._offsets = array("Q")
        self.bytes_written = 0

    @property
    def near_limit(self):
        # Reserve one maximum-sized step and a small terminal observation.
        return (
            self.bytes_written + self.limits["max_record_bytes"] + 2048 > self.limits["max_bytes"]
        )

    def append_encoded(self, encoded):
        if (
            len(encoded) + 1 > self.limits["max_record_bytes"]
            or self.bytes_written + len(encoded) + 1 > self.limits["max_bytes"]
        ):
            raise TraceCapacityError("trace capacity exceeded; complete record was not stored")
        self._stream.seek(self.bytes_written)
        self._stream.write(encoded + b"\n")
        self._offsets.append(self.bytes_written)
        self.bytes_written += len(encoded) + 1

    def __len__(self):
        return len(self._offsets)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        self._stream.seek(self._offsets[index])
        return json.loads(self._stream.readline())

    def iter_encoded(self):
        for offset in self._offsets:
            self._stream.seek(offset)
            yield self._stream.readline()

    def close(self):
        self._stream.close()


class FileTrace:
    """Reopen a verified JSONL file for each traversal; no full-file allocation."""

    def __init__(self, path, expected=None):
        self.path = Path(path)
        self.expected = expected

    def __iter__(self):
        for line in self.iter_encoded():
            yield json.loads(line)

    def __len__(self):
        return sum(1 for _ in self.iter_encoded())

    def iter_encoded(self):
        digest, size = hashlib.sha256(), 0
        with self.path.open("rb") as stream:
            while line := stream.readline(MAX_RECORD_BYTES + 1):
                if len(line) > MAX_RECORD_BYTES:
                    raise TraceCapacityError("trace record exceeds diagnostic limit")
                size += len(line)
                if size > MAX_TRACE_BYTES:
                    raise TraceCapacityError("trace exceeds diagnostic limit")
                digest.update(line)
                yield line
        if self.expected and {"sha256": digest.hexdigest(), "bytes": size} != self.expected:
            raise ValueError("checksum mismatch: trace.jsonl")


def encoded_rows(tape):
    if hasattr(tape, "iter_encoded"):
        yield from tape.iter_encoded()
    else:
        for row in tape:
            yield canonical(row) + b"\n"
