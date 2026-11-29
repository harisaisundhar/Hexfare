from dataclasses import asdict, dataclass, field


@dataclass(frozen=True, slots=True)
class Config:
    radius_m: float = 2_000
    speed_mps: float = 8
    lease_us: int = 3_000_000
    freshness_us: int = 5_000_000
    max_requests: int = 100_000
    policy: str = "greedy"
    batch_window_us: int = 500_000
    batch_limit: int = 256
    candidate_limit: int = 32
    routing_hash: str | None = None

    def __post_init__(self):
        if self.routing_hash is not None and (
            not isinstance(self.routing_hash, str)
            or len(self.routing_hash) != 64
            or any(c not in "0123456789abcdef" for c in self.routing_hash)
        ):
            raise ValueError("routing_hash must identify a frozen road model")
        if not (0 < self.radius_m <= 20_000 and 0 < self.speed_mps <= 100):
            raise ValueError("radius/speed outside supported range")
        if self.policy not in {"greedy", "batch"}:
            raise ValueError("policy must be greedy or batch")
        if (
            min(
                self.lease_us,
                self.freshness_us,
                self.max_requests,
                self.batch_window_us,
                self.batch_limit,
                self.candidate_limit,
            )
            <= 0
        ):
            raise ValueError("limits and durations must be positive")


@dataclass(slots=True)
class Driver:
    driver_id: str
    lat: float
    lon: float
    session: int = 1
    seq: int = -1
    revision: int = 0
    seen_us: int = 0
    online: bool = True
    hold_id: str | None = None
    assignment_id: str | None = None


@dataclass(slots=True)
class Request:
    request_id: str
    rider_id: str
    lat: float
    lon: float
    created_us: int
    deadline_us: int
    status: str = "searching"
    hold_id: str | None = None
    assignment_id: str | None = None
    attempted: set[str] = field(default_factory=set)

    def payload(self) -> tuple:
        return self.rider_id, self.lat, self.lon, self.deadline_us - self.created_us


@dataclass(slots=True)
class Hold:
    hold_id: str
    request_id: str
    driver_id: str
    session: int
    expires_us: int
    pickup_ms: int


@dataclass(slots=True)
class Assignment:
    assignment_id: str
    request_id: str
    driver_id: str
    committed_us: int
    pickup_ms: int
    status: str = "active"


def record(value):
    data = asdict(value)
    if "attempted" in data:
        data["attempted"] = sorted(data["attempted"])
    return data
