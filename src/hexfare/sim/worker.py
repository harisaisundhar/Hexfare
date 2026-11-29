"""Bounded reducer subprocess protocol; no artifact-provided code is executed."""

import json
import sys

from hexfare.sim.recipe import evaluate
from hexfare.sim.trace import encoded_rows


def main():
    raw = sys.stdin.buffer.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("worker input too large")
    request = json.loads(raw)
    result = evaluate(request["recipe"], control=request.get("control", False), materialize=False)
    tape = result.get("tape")
    try:
        if tape is not None:
            with open(request["trace_path"], "wb") as stream:
                for chunk in encoded_rows(tape):
                    stream.write(chunk)
        # Only bounded metadata crosses the pipe. Candidate tapes stay on disk.
        result = {
            key: value
            for key, value in result.items()
            if key in {"outcome", "failure", "trace_hash", "trace_limits", "reason"}
        }
        print(json.dumps(result, separators=(",", ":"), allow_nan=False))
    finally:
        if tape is not None:
            tape.close()


if __name__ == "__main__":
    main()
