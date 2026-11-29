"""Deterministic synthetic fleet and byte-verifiable ingress replay.

Random values are keyed by semantic identity, so a changed policy cannot consume
another rider's acceptance or arrival draws. The tape records solver completions.
"""

import hashlib
import heapq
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
from hexfare.core.model import Config, record
from hexfare.provenance import provenance
from hexfare.sim.checks import Violation, check
from hexfare.sim.trace import TraceCapacityError, TraceTape, canonical
from hexfare.solver import solve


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
    offer_delay_us: int | None = None
    timer_delay_us: int = 0

    def __post_init__(self):
        integers = (
            self.seed,
            self.drivers,
            self.riders,
            self.duration_us,
            self.trip_us,
            self.timer_delay_us,
        )
        if self.offer_delay_us is not None:
            integers += (self.offer_delay_us,)
        if any(type(value) is not int for value in integers):
            raise ValueError(
                "scenario identities, dimensions and microsecond times must be integers"
            )
        if not (1 <= self.drivers <= 20_000 and 0 <= self.riders <= 100_000):
            raise ValueError("scenario fleet/request limits exceeded")
        if self.duration_us <= 0 or self.trip_us < 0:
            raise ValueError("scenario durations must be positive")
        if self.timer_delay_us < 0 or (self.offer_delay_us is not None and self.offer_delay_us < 0):
            raise ValueError("delivery delays must be nonnegative")
        if any(not 0 <= p <= 1 for p in (self.offer_loss, self.decline_rate, self.duplicate_rate)):
            raise ValueError("fault probabilities must be between zero and one")


class Recorder:
    def __init__(self, actor: Dispatcher, *, trace_limits=None, recipe=None):
        self.actor = actor
        self.tape = TraceTape(**(trace_limits or {}))
        self.digest = hashlib.sha256()
        self.failure = None
        self.recipe = recipe

    def apply(self, event, at_us: int):
        if self.tape.near_limit:
            self.fail(
                Violation("TRACE_BUDGET", "trace byte budget exhausted before next step"), "capture"
            )
        before = None
        request_id = None
        live_hold = True
        if isinstance(event, Ping):
            driver = self.actor.drivers.get(event.driver_id)
            if driver and driver.session != event.session:
                before = record(driver)
        if isinstance(event, Accept):
            hold = self.actor.holds.get(event.hold_id)
            if hold:
                request_id = hold.request_id
            live_hold = bool(
                hold
                and hold.driver_id == event.driver_id
                and hold.session == event.session
                and at_us < hold.expires_us
            )
            live_hold |= event.hold_id in self.actor.hold_results
        row = {
            "at_us": at_us,
            "event": encode_event(event),
        }
        phase = "step"
        try:
            effects = self.actor.step(event, at_us)
            row["effects"] = [{"type": type(e).__name__, "data": asdict(e)} for e in effects]
            phase = "after_step"
            check(self.actor)
            if before is not None and record(self.actor.drivers[event.driver_id]) != before:
                raise Violation("SESSION_FENCE", "a replaced session changed driver state")
            if not live_hold and any(isinstance(e, Send) and e.kind == "Assigned" for e in effects):
                raise Violation("LIVE_HOLD_REQUIRED", "commit without a live hold")
        except Exception as exc:
            row.setdefault("effects", None)
            self.failure = {
                "category": "invariant" if isinstance(exc, Violation) else "exception",
                "check_id": getattr(exc, "code", type(exc).__name__),
                "check_version": 1,
                "phase": phase,
                "operation_kind": type(event).__name__,
                "subject_roots": {
                    key: getattr(event, key)
                    for key in ("driver_id", "request_id")
                    if hasattr(event, key)
                },
                "detail": str(exc),
            }
            if request_id is not None:
                self.failure["subject_roots"]["request_id"] = request_id
            row["failure"] = self.failure
            self._append(row)
            raise CapturedFailure(self) from exc
        self._append(row)
        return effects

    def _append(self, row):
        if len(self.tape) % 128 == 0:
            try:
                row["state_hash"] = hashlib.sha256(canonical(self.actor.snapshot())).hexdigest()
            except Exception:
                if self.failure is None:
                    raise
        encoded = canonical(row)
        try:
            self.tape.append_encoded(encoded)
        except (TraceCapacityError, OSError) as exc:
            raise IncompleteCapture(self, row, exc) from exc
        self.digest.update(len(encoded).to_bytes(8, "big"))
        self.digest.update(encoded)

    def hexdigest(self):
        digest = self.digest.copy()
        digest.update(canonical(self.actor.snapshot()))
        return digest.hexdigest()

    def finalize(self):
        if any(r.status not in TERMINAL for r in self.actor.requests.values()):
            self.fail(Violation("LIVE", "requests remained unresolved after drain"), "finalize")
        if any(a.status == "active" for a in self.actor.assignments.values()):
            self.fail(Violation("LIVE_TRIP", "assignments remained active after drain"), "finalize")

    def solve(self, effect):
        try:
            return solve(effect)
        except Exception as exc:
            self.failure = {
                "category": "exception",
                "check_id": type(exc).__name__,
                "check_version": 1,
                "phase": "solver",
                "operation_kind": "Solve",
                "subject_roots": {},
                "detail": str(exc),
            }
            self._append(
                {
                    "at_us": self.actor.now_us,
                    "observation": "solver",
                    "effect": asdict(effect),
                    "effects": None,
                    "failure": self.failure,
                }
            )
            raise CapturedFailure(self) from exc

    def fail(self, error, phase):
        self.failure = {
            "category": "invariant",
            "check_id": error.code,
            "check_version": 1,
            "phase": phase,
            "operation_kind": "Observation",
            "subject_roots": {},
            "detail": str(error),
        }
        self._append(
            {
                "at_us": self.actor.now_us,
                "observation": phase,
                "effects": None,
                "failure": self.failure,
            }
        )
        raise CapturedFailure(self) from error


class CapturedFailure(Violation):
    def __init__(self, recorder):
        self.recorder = recorder
        super().__init__(recorder.failure["check_id"], recorder.failure["detail"])


class IncompleteCapture(RuntimeError):
    """Keep a bounded prefix and the original failure without promising replay."""

    def __init__(self, recorder, row, error):
        self.recorder = recorder
        self.capture_error = {
            "category": type(error).__name__,
            "detail": str(error),
            "stored_events": len(recorder.tape),
            "stored_bytes": recorder.tape.bytes_written,
            "unrecorded_at_us": row["at_us"],
            "unrecorded_kind": row.get("event", {}).get("type", row.get("observation")),
        }
        super().__init__(f"incomplete trace capture: {error}")


def scenario_recipe(scenario: Scenario, config: Config | None = None, *, mutation_id=None):
    """Original dimensions remain fixed when masks remove complete root groups."""
    return {
        "schema_version": 1,
        "kind": "synthetic",
        "scenario": asdict(scenario),
        "config": asdict(config or Config()),
        "mutation_id": mutation_id,
        "enabled_groups": [f"d{i:05}" for i in range(scenario.drivers)]
        + [f"r{i:06}" for i in range(scenario.riders)],
    }


def simulate(scenario: Scenario, config: Config | None = None, *, mutation_id=None) -> dict:
    execution = run_scenario(
        scenario_recipe(scenario, config, mutation_id=mutation_id), capture_frames=True
    )
    tape = execution["tape"]
    try:
        return {**execution, "tape": list(tape)}
    finally:
        tape.close()


def run_scenario(recipe, *, capture_frames=False) -> dict:
    from hexfare.sim.recipe import actor_for, validate

    validate(recipe)
    scenario = Scenario(**recipe["scenario"])
    enabled = set(recipe["enabled_groups"])
    actor = actor_for(recipe["mutation_id"], recipe["config"])
    recorder = Recorder(actor, recipe=recipe)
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
        if identity not in enabled:
            continue
        schedule(0, Register(identity, position(identity, "lat"), position(identity, "lon")))
        schedule(
            1_000_000 + i * 1_000_000 // scenario.drivers,
            Ping(identity, 1, 1, position(identity, "lat"), position(identity, "lon")),
        )
    for i in range(scenario.riders):
        identity = f"r{i:06}"
        if identity not in enabled:
            continue
        at_us = 1 + int(keyed(scenario.seed, identity, "arrival") * scenario.duration_us)
        event = Ride(identity, identity, position(identity, "lat"), position(identity, "lon"))
        schedule(at_us, event)
        if keyed(scenario.seed, identity, "duplicate") < scenario.duplicate_rate:
            schedule(at_us + 20_000, event)

    fault_counts = Counter()
    while heap:
        at_us, _, event = heapq.heappop(heap)
        if len(recorder.tape) >= 2_000_000:
            recorder.fail(Violation("STORM", "two million event budget exceeded"), "harness")
        effects = recorder.apply(event, at_us)
        if isinstance(event, Ping) and at_us < scenario.duration_us:
            driver = actor.drivers[event.driver_id]
            schedule(
                at_us + 1_000_000,
                Ping(driver.driver_id, driver.session, event.seq + 1, driver.lat, driver.lon),
            )
        for effect in effects:
            if isinstance(effect, Schedule):
                schedule(
                    effect.at_us + scenario.timer_delay_us, Timer(effect.kind, effect.identity)
                )
            elif isinstance(effect, Solve):
                schedule(at_us + 1_000, recorder.solve(effect))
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
                if scenario.offer_delay_us is not None:
                    delay = scenario.offer_delay_us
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
        if capture_frames and at_us >= next_frame:
            frames.append(actor.snapshot())
            next_frame = at_us + 1_000_000
    recorder.finalize()
    if capture_frames:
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
        "trace_limits": recorder.tape.limits,
        "frames": frames,
        "final_state": actor.snapshot(),
    }


def replay(artifact: dict) -> dict:
    if artifact.get("schema_version") != 1:
        raise ValueError("unsupported replay schema")
    recorder = Recorder(Dispatcher(Config(**artifact["config"])))
    try:
        return _replay_success(artifact, recorder)
    finally:
        recorder.tape.close()


def _replay_success(artifact, recorder):
    for index, row in enumerate(artifact["tape"]):
        recorder.apply(decode_event(row["event"]), row["at_us"])
        if canonical(recorder.tape[-1]) != canonical(row):
            raise Violation("REPLAY", f"first divergence at tape record {index}")
    actual = recorder.hexdigest()
    if actual != artifact["trace_hash"]:
        raise Violation("REPLAY", "final state digest differs")
    return {"verified": True, "events": len(recorder.tape), "trace_hash": actual}
