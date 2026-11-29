"""Cumulative Prometheus histograms; observations stay outside the domain core."""

from dataclasses import dataclass, field
from math import isfinite


@dataclass(slots=True)
class Histogram:
    bounds: tuple[float, ...] = (0.0001, 0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 1)
    buckets: list[int] = field(default_factory=list)
    count: int = 0
    total: float = 0

    def __post_init__(self):
        if (
            any(not isfinite(b) or b <= 0 for b in self.bounds)
            or tuple(sorted(set(self.bounds))) != self.bounds
        ):
            raise ValueError("histogram boundaries must be finite, positive and increasing")
        self.buckets = [0] * len(self.bounds)

    def observe(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("histogram requires nonnegative finite observations")
        self.count += 1
        self.total += seconds
        for i, bound in enumerate(self.bounds):
            self.buckets[i] += seconds <= bound

    def prometheus(self, name):
        lines = [f"# TYPE {name} histogram"]
        lines += [
            f'{name}_bucket{{le="{bound:g}"}} {value}'
            for bound, value in zip(self.bounds, self.buckets, strict=True)
        ]
        lines += [
            f'{name}_bucket{{le="+Inf"}} {self.count}',
            f"{name}_count {self.count}",
            f"{name}_sum {self.total:.9f}",
        ]
        return "\n".join(lines)
