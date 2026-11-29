from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Send:
    audience: str
    actor_id: str
    kind: str
    data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Schedule:
    at_us: int
    kind: str
    identity: str


@dataclass(frozen=True, slots=True)
class Solve:
    job_id: str
    # (request, driver, revision, integer pickup cost in milliseconds)
    edges: tuple[tuple[str, str, int, int], ...]
    requests: tuple[str, ...]


type Effect = Send | Schedule | Solve
