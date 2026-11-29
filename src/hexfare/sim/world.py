"""Deterministic synthetic fleet and byte-verifiable ingress replay.

Random values are keyed by semantic identity, so a changed policy cannot consume
another rider's acceptance or arrival draws. The tape records solver completions.
"""

import hashlib
import heapq
import json
from collections import Counter
from dataclasses import asdict, dataclass

from hexfare import __version__
from hexfare.core.dispatch import TERMINAL, Dispatcher
from hexfare.core.effects import Schedule, Send, Solve
from hexfare.core.events import (
    Accept,
    Complete,
    Ping,
    Register,
    Ride,
    Timer,
    decode_event,
    encode_event,
)
from hexfare.core.model import Config
from hexfare.provenance import provenance
from hexfare.sim.checks import Violation, check
from hexfare.solver import solve


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def keyed(seed: int, *parts) -> float:
    value = hashlib.blake2b(canonical([seed, *parts]), digest_size=8).digest()
    return int.from_bytes(value, "big") / 2**64


@dataclass(frozen=True, slots=True)
class Scenario:
    seed: int = 42
    drivers: int = 100
    riders: int = 160
    duration_us: int = 60_000_000
    trip_us: int = 8_000_000
    offer_loss: float = 0.02
    decline_rate: float = 0.05
    duplicate_rate: float = 0.05

    def __post_init__(self):
        if not (1 <= self.drivers <= 20_000 and 0 <= self.riders <= 100_000):
            raise ValueError("scenario fleet/request limits exceeded")
        if self.duration_us <= 0 or self.trip_us < 0:
            raise ValueError("scenario durations must be positive")
        if any(not 0 <= p <= 1 for p in (self.offer_loss, self.decline_rate, self.duplicate_rate)):
            raise ValueError("fault probabilities must be between zero and one")


class Recorder:
    def __init__(self, actor: Dispatcher):
        self.actor = actor
        self.tape: list[dict] = []
        self.digest = hashlib.sha256()

    def apply(self, event, at_us: int):
        effects = self.actor.step(event, at_us)
        check(self.actor)
        row = {
            "at_us": at_us,
            "event": encode_event(event),
            "effects": [{"type": type(e).__name__, "data": asdict(e)} for e in effects],
        }
        if len(self.tape) % 128 == 0:
            row["state_hash"] = hashlib.sha256(canonical(self.actor.snapshot())).hexdigest()
        encoded = canonical(row)
        self.digest.update(len(encoded).to_bytes(8, "big"))
        self.digest.update(encoded)
        self.tape.append(row)
        return effects

    def hexdigest(self):
        digest = self.digest.copy()
        digest.update(canonical(self.actor.snapshot()))
        return digest.hexdigest()


def simulate(scenario: Scenario, config: Config | None = None) -> dict:
    actor = Dispatcher(config)
    recorder = Recorder(actor)
    heap = []
    sequence = 0
    frames = []
    next_frame = 0

    def schedule(at_us, event):
        nonlocal sequence
        sequence += 1
        heapq.heappush(heap, (at_us, sequence, event))

    def position(identity, axis):
        center, width = (40.755, 0.055) if axis == "lat" else (-73.985, 0.035)
        return center + (keyed(scenario.seed, identity, axis) - 0.5) * width

    for i in range(scenario.drivers):
        identity = f"d{i:05}"
        schedule(0, Register(identity, position(identity, "lat"), position(identity, "lon")))
        schedule(
            1_000_000 + i * 1_000_000 // scenario.drivers,
            Ping(identity, 1, 1, position(identity, "lat"), position(identity, "lon")),
        )
    for i in range(scenario.riders):
        identity = f"r{i:06}"
        at_us = 1 + int(keyed(scenario.seed, identity, "arrival") * scenario.duration_us)
        event = Ride(identity, identity, position(identity, "lat"), position(identity, "lon"))
        schedule(at_us, event)
        if keyed(scenario.seed, identity, "duplicate") < scenario.duplicate_rate:
            schedule(at_us + 20_000, event)

    fault_counts = Counter()
    while heap:
        at_us, _, event = heapq.heappop(heap)
        if len(recorder.tape) >= 2_000_000:
            raise Violation("STORM", "two million event budget exceeded")
        effects = recorder.apply(event, at_us)
        if isinstance(event, Ping) and at_us < scenario.duration_us:
            driver = actor.drivers[event.driver_id]
            schedule(
                at_us + 1_000_000,
                Ping(driver.driver_id, driver.session, event.seq + 1, driver.lat, driver.lon),
            )
        for effect in effects:
            if isinstance(effect, Schedule):
                schedule(effect.at_us, Timer(effect.kind, effect.identity))
            elif isinstance(effect, Solve):
                schedule(at_us + 1_000, solve(effect))
            elif isinstance(effect, Send) and effect.kind == "Offer":
                data = effect.data
                if (
                    keyed(scenario.seed, data["request_id"], effect.actor_id, "lost")
                    < scenario.offer_loss
                ):
                    fault_counts["lost_offers"] += 1
                    continue
                accepted = (
                    keyed(scenario.seed, data["request_id"], effect.actor_id, "accept")
                    >= scenario.decline_rate
                )
                if not accepted:
                    fault_counts["declines"] += 1
                delay = 10_000 + int(
                    keyed(scenario.seed, data["request_id"], effect.actor_id, "delay") * 150_000
                )
                schedule(
                    at_us + delay,
                    Accept(effect.actor_id, data["session"], data["hold_id"], accepted),
                )
            elif isinstance(effect, Send) and effect.kind == "Assigned":
                data = effect.data
                driver = actor.drivers[effect.actor_id]
                # Include pickup occupancy. Eight seconds is only the in-trip duration.
                schedule(
                    at_us + data["pickup_ms"] * 1000 + scenario.trip_us,
                    Complete(driver.driver_id, driver.session, data["assignment_id"]),
                )
        if at_us >= next_frame:
            frames.append(actor.snapshot())
            next_frame = at_us + 1_000_000
    if any(r.status not in TERMINAL for r in actor.requests.values()):
        raise Violation("LIVE", "requests remained unresolved after drain")
    if any(a.status == "active" for a in actor.assignments.values()):
        raise Violation("LIVE_TRIP", "assignments remained active after drain")
    frames.append(actor.snapshot())
    counts = Counter(r.status for r in actor.requests.values())
    pickup = sorted(a.pickup_ms for a in actor.assignments.values())
    return {
        "schema_version": 1,
        "hexfare_version": __version__,
        "environment": provenance(),
        "scenario": asdict(scenario),
        "config": asdict(actor.config),
        "trace_hash": recorder.hexdigest(),
        "events": len(recorder.tape),
        "outcomes": dict(sorted(counts.items())),
        "faults": dict(fault_counts),
        "mean_pickup_ms": sum(pickup) / len(pickup) if pickup else None,
        "tape": recorder.tape,
        "frames": frames,
        "final_state": actor.snapshot(),
    }


def replay(artifact: dict) -> dict:
    if artifact.get("schema_version") != 1:
        raise ValueError("unsupported replay schema")
    recorder = Recorder(Dispatcher(Config(**artifact["config"])))
    for index, row in enumerate(artifact["tape"]):
        recorder.apply(decode_event(row["event"]), row["at_us"])
        if canonical(recorder.tape[-1]) != canonical(row):
            raise Violation("REPLAY", f"first divergence at tape record {index}")
    actual = recorder.hexdigest()
    if actual != artifact["trace_hash"]:
        raise Violation("REPLAY", "final state digest differs")
    return {"verified": True, "events": len(recorder.tape), "trace_hash": actual}
