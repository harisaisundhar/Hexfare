"""Deterministic straight-line movement; road geometry is deliberately not inferred."""

from dataclasses import dataclass, fields

from hexfare.routing.road import Route


@dataclass(frozen=True, slots=True)
class Heartbeat:
    driver_id: str


@dataclass(frozen=True, slots=True)
class Finish:
    driver_id: str
    assignment_id: str


@dataclass(frozen=True, slots=True)
class PriceTick:
    pass


@dataclass(frozen=True, slots=True)
class Journey:
    assignment_id: str
    request_id: str
    driver_id: str
    started_us: int
    pickup_us: int
    end_us: int
    start_lat: float
    start_lon: float
    pickup_lat: float
    pickup_lon: float
    dropoff_lat: float
    dropoff_lon: float
    pickup_path: Route | None = None
    occupied_path: Route | None = None

    def position(self, at_us):
        if at_us < self.pickup_us:
            fraction = (at_us - self.started_us) / max(1, self.pickup_us - self.started_us)
            start, end = (self.start_lat, self.start_lon), (self.pickup_lat, self.pickup_lon)
        else:
            fraction = (at_us - self.pickup_us) / max(1, self.end_us - self.pickup_us)
            start, end = (self.pickup_lat, self.pickup_lon), (self.dropoff_lat, self.dropoff_lon)
        fraction = min(1, max(0, fraction))
        path = self.pickup_path if at_us < self.pickup_us else self.occupied_path
        if path is not None:
            return path.position(fraction)
        return tuple(a + (b - a) * fraction for a, b in zip(start, end, strict=True))

    def frame(self, at_us):
        data = {
            field.name: getattr(self, field.name)
            for field in fields(self)
            if field.name not in {"pickup_path", "occupied_path"}
        }
        return {
            **data,
            "phase": "pickup" if at_us < self.pickup_us else "occupied",
            "pickup_geometry": self.pickup_path.geometry() if self.pickup_path else None,
            "occupied_geometry": self.occupied_path.geometry() if self.occupied_path else None,
        }
