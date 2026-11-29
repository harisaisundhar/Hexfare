"""One supervised study arm. Parent controls paths, time budget and protocol."""

import json
import sys
from pathlib import Path

from hexfare.sim.artifacts import captured_execution, save_bundle
from hexfare.sim.runs import run_to_directory
from hexfare.sim.world import CapturedFailure, IncompleteCapture


def main():
    raw = sys.stdin.buffer.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("study worker input exceeds 4 MB")
    request = json.loads(raw)
    try:
        result = run_to_directory(request["recipe"], request["output"])
        print(json.dumps({"status": "complete", **result}, allow_nan=False))
    except (CapturedFailure, IncompleteCapture) as exc:
        try:
            bundle = save_bundle(
                Path(request["output"]).parent.parent / "failures", captured_execution(exc)
            )
            print(
                json.dumps({"status": "failed", "failure_bundle": str(bundle), "detail": str(exc)})
            )
        finally:
            exc.recorder.tape.close()
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
