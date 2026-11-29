"""The dispatch travel port: deterministic estimates, no I/O or wall-clock access."""

from typing import Protocol

type Position = tuple[float, float]


class TravelEstimate(Protocol):
    @property
    def duration_us(self) -> int: ...


class TravelModel(Protocol):
    fingerprint: str

    def route(self, start: Position, end: Position) -> TravelEstimate | None:
        """None means unavailable; resource failures must raise rather than fabricate costs."""
        ...
