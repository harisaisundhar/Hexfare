"""Bounded reducer subprocess protocol; no artifact-provided code is executed."""

import json
import sys

from hexfare.sim.recipe import evaluate


def main():
    raw = sys.stdin.buffer.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("worker input too large")
    request = json.loads(raw)
    result = evaluate(request["recipe"], control=request.get("control", False))
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
