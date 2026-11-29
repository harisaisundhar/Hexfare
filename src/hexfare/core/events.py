"""Domain commands. Hosts provide time and authenticate the originating actor."""

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Register:
    driver_id: str
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class Ping:
    driver_id: str
    session: int
    seq: int
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class Ride:
    request_id: str
    rider_id: str
    lat: float
    lon: float
    patience_us: int = 5_000_000


@dataclass(frozen=True, slots=True)
class Accept:
    driver_id: str
    session: int
    hold_id: str
    accepted: bool = True


@dataclass(frozen=True, slots=True)
class Complete:
    driver_id: str
    session: int
    assignment_id: str


@dataclass(frozen=True, slots=True)
class Cancel:
    request_id: str
    rider_id: str


@dataclass(frozen=True, slots=True)
class Disconnect:
    driver_id: str
    session: int


@dataclass(frozen=True, slots=True)
class Timer:
    kind: str
    identity: str


@dataclass(frozen=True, slots=True)
class BatchResult:
    job_id: str
    pairs: tuple[tuple[str, str, int], ...]


@dataclass(frozen=True, slots=True)
class BatchFailed:
    job_id: str
    reason: str


type Event = (
    Register
    | Ping
    | Ride
    | Accept
    | Complete
    | Cancel
    | Disconnect
    | Timer
    | BatchResult
    | BatchFailed
)

_TYPES = {
    t.__name__: t
    for t in (
        Register,
        Ping,
        Ride,
        Accept,
        Complete,
        Cancel,
        Disconnect,
        Timer,
        BatchResult,
        BatchFailed,
    )
}
CLIENT_TYPES = frozenset({"Register", "Ping", "Ride", "Accept", "Complete", "Cancel"})


def encode_event(event: Event) -> dict[str, Any]:
    return {"type": type(event).__name__, "data": asdict(event)}


def decode_event(value: dict[str, Any]) -> Event:
    cls = _TYPES[value["type"]]
    data = dict(value["data"])
    if cls is BatchResult:
        data["pairs"] = tuple(tuple(row) for row in data["pairs"])
    return cls(**data)
