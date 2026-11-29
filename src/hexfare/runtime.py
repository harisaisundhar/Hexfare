"""Explicit event-loop selection shared by the server and load workers."""

import asyncio


def run(coroutine, event_loop="asyncio"):
    if event_loop == "asyncio":
        return asyncio.run(coroutine)
    if event_loop != "uvloop":
        coroutine.close()
        raise ValueError("unknown event loop")
    try:
        import uvloop
    except ImportError as exc:
        coroutine.close()
        raise RuntimeError("uvloop requires the optional uvloop extra") from exc
    return uvloop.run(coroutine)
