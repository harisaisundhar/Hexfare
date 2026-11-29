import json
import math
from dataclasses import fields
from functools import lru_cache
from typing import get_type_hints

from hexfare.core.events import CLIENT_TYPES, decode_event


@lru_cache(maxsize=len(CLIENT_TYPES))
def _schema(event_type):
    hints = get_type_hints(event_type)
    return tuple((field.name, hints[field.name]) for field in fields(event_type))


def decode_client(raw: str | bytes, run_id: str):
    if len(raw) > 16_384:
        raise ValueError("message exceeds 16 KiB")
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("run_id") != run_id:
        raise ValueError("wrong or missing run_id")
    if value.get("schema_version") != 1 or value.get("type") not in CLIENT_TYPES:
        raise ValueError("unsupported protocol version or command")
    data = value.get("data")
    if not isinstance(data, dict):
        raise ValueError("command data must be an object")
    try:
        event = decode_event(value)
    except (TypeError, KeyError) as exc:
        raise ValueError("command has missing or unknown fields") from exc
    for name, expected in _schema(type(event)):
        item = getattr(event, name)
        if expected is float:
            valid = type(item) in {int, float} and math.isfinite(item)
        else:
            valid = type(item) is expected
        if not valid:
            raise ValueError(f"invalid type for {name}")
        if isinstance(item, str) and not 1 <= len(item) <= 128:
            raise ValueError(f"invalid length for {name}")
    return event
