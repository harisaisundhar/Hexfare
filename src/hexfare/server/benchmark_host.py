"""Dedicated bounded benchmark authority; never used by normal serving."""

import sys

from hexfare.runtime import run
from hexfare.server.host import run as serve

if __name__ == "__main__":
    port, http_port, event_loop, control = sys.argv[1:]
    run(
        serve(int(port), int(http_port), benchmark_control=control or None, benchmark_mode=True),
        event_loop,
    )
