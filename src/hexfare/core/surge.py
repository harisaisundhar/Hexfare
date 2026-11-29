"""Transparent pressure controller; policy experiments, not calibrated economics."""

from dataclasses import dataclass
from math import exp, log


@dataclass(slots=True)
class Surge:
    half_life_s: float = 3.11
    horizon_s: float = 30
    ceiling: float = 3
    rate_per_s: float = 0.25
    multiplier: float = 1
    arrival_rate: float = 0
    idle: float = 0
    enabled: bool = False

    def tick(self, arrivals: int, idle: int, elapsed_s: float) -> float:
        if elapsed_s <= 0 or arrivals < 0 or idle < 0:
            raise ValueError("positive elapsed time and nonnegative counts required")
        alpha = 1 - exp(-log(2) * elapsed_s / self.half_life_s)
        self.arrival_rate += alpha * (arrivals / elapsed_s - self.arrival_rate)
        self.idle += alpha * (idle - self.idle)
        pressure = (self.arrival_rate * self.horizon_s + 1) / (self.idle + 1)
        if pressure >= 1.2:
            self.enabled = True
        elif pressure <= 1:
            self.enabled = False
        target = min(self.ceiling, 1 + max(0, pressure - 1.1)) if self.enabled else 1
        limit = self.rate_per_s * elapsed_s
        self.multiplier += max(-limit, min(limit, target - self.multiplier))
        return self.multiplier
