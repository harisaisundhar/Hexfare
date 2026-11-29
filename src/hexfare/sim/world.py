"""Deterministic synthetic fleet and byte-verifiable ingress replay.

Random values are keyed by semantic identity, so a changed policy cannot consume
another rider's acceptance or arrival draws. The tape records solver completions.
"""

import hashlib
import heapq
import math
from collections import Counter
from dataclasses import asdict, dataclass

from h3.api import basic_int as h3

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
from hexfare.core.surge import Surge
from hexfare.provenance import provenance
from hexfare.sim.checks import Violation, check
from hexfare.sim.metrics import summarize
from hexfare.sim.motion import Finish, Heartbeat, Journey, PriceTick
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
    movement: str = "linear"
    surge: bool = False
    price_elasticity: float = 0.5
    occupied_time: str = "observed"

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
        if self.movement not in {"static", "linear", "road"} or type(self.surge) is not bool:
            raise ValueError("invalid movement or surge policy")
        if not 0 <= self.price_elasticity <= 5:
            raise ValueError("price elasticity must be in [0,5]")
        if self.occupied_time not in {"observed", "model"}:
            raise ValueError("occupied time must be observed or model")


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

    def route(self, start, end, request_id, at_us, *, required=False):
        try:
            result = self.actor.routing.route(start, end)
            if required and result is None:
                raise Violation("ROAD_ROUTE", "committed pickup lost its frozen route")
            return result
        except Exception as exc:
            self.failure = {
                "category": "invariant" if isinstance(exc, Violation) else "exception",
                "check_id": getattr(exc, "code", type(exc).__name__),
                "check_version": 1,
                "phase": "routing",
                "operation_kind": "Route",
                "subject_roots": {"request_id": request_id},
                "detail": str(exc),
            }
            self._append(
                {
                    "at_us": at_us,
                    "observation": "routing",
                    "start": start,
                    "end": end,
                    "request_id": request_id,
                    "required": required,
                    "effects": None,
                    "failure": self.failure,
                }
            )
            raise CapturedFailure(self) from exc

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


def historical_recipe(workload, *, drivers=30, seed=42, config=None, surge=False):
    from hexfare.data.trips import validate_workload

    trips = validate_workload(workload)
    scenario = Scenario(
        seed=seed,
        drivers=drivers,
        riders=len(trips),
        duration_us=workload["duration_us"],
        surge=surge,
    )
    recipe = scenario_recipe(scenario, config)
    return {
        **recipe,
        "kind": "historical",
        "workload": workload,
        "enabled_groups": [f"d{i:05}" for i in range(drivers)] + [t.request_id for t in trips],
    }


def run_scenario(recipe, *, capture_frames=False) -> dict:
    from hexfare.sim.recipe import actor_for, validate

    validate(recipe)
    scenario = Scenario(**recipe["scenario"])
    enabled = set(recipe["enabled_groups"])
    actor = actor_for(recipe["mutation_id"], recipe["config"], recipe.get("routing"))
    routing = actor.routing
    if (scenario.movement == "road") != (routing is not None):
        raise ValueError("road movement requires its frozen matching model")
    if routing is None and scenario.occupied_time == "model":
        raise ValueError("modeled occupied duration requires a road model")
    recorder = Recorder(actor, recipe=recipe)
    heap = []
    sequence = 0
    frames = []
    next_frame = 0
    motion, journeys, demand, pricing = {}, [], {}, []
    controller, arrivals = Surge(), 0
    occupied_paths = {}

    def schedule(at_us, event):
        nonlocal sequence
        sequence += 1
        heapq.heappush(heap, (at_us, sequence, event))

    def position(identity, axis):
        if routing:
            node = routing.spawn_nodes[
                min(
                    len(routing.spawn_nodes) - 1,
                    int(keyed(scenario.seed, identity, "road-node") * len(routing.spawn_nodes)),
                )
            ]
            return routing.nodes[node][0 if axis == "lat" else 1]
        center, width = (40.755, 0.055) if axis == "lat" else (-73.985, 0.035)
        return center + (keyed(scenario.seed, identity, axis) - 0.5) * width

    if recipe["kind"] == "historical":
        trips = {t["request_id"]: t for t in recipe["workload"]["trips"]}
    else:
        trips = {}
        for i in range(scenario.riders):
            identity = f"r{i:06}"
            lat, lon = position(identity, "lat"), position(identity, "lon")
            angle = keyed(scenario.seed, identity, "bearing") * math.tau
            distance = actor.config.speed_mps * scenario.trip_us / 1_000_000
            trips[identity] = {
                "request_id": identity,
                "at_us": 1 + int(keyed(scenario.seed, identity, "arrival") * scenario.duration_us),
                "pickup_lat": lat,
                "pickup_lon": lon,
                "dropoff_lat": lat + math.degrees(distance * math.cos(angle) / 6_371_000),
                "dropoff_lon": lon
                + math.degrees(
                    distance * math.sin(angle) / (6_371_000 * math.cos(math.radians(lat)))
                ),
                "duration_us": scenario.trip_us,
                "distance_m": distance,
            }
            if routing:
                trips[identity]["dropoff_lat"] = position(identity + "-destination", "lat")
                trips[identity]["dropoff_lon"] = position(identity + "-destination", "lon")
                if (trips[identity]["dropoff_lat"], trips[identity]["dropoff_lon"]) == (lat, lon):
                    alternatives = [p for _, p in sorted(routing.nodes.items()) if p != (lat, lon)]
                    trips[identity]["dropoff_lat"], trips[identity]["dropoff_lon"] = alternatives[0]
    frame_interval = max(
        1_000_000,
        math.ceil(
            (
                scenario.duration_us
                + max((t["duration_us"] for t in trips.values()), default=0)
                + actor.config.radius_m / actor.config.speed_mps * 1_000_000
                + 60_000_000
            )
            / 120
        ),
    )
    fleet_roots = []
    for i in range(scenario.drivers):
        identity = f"d{i:05}"
        if identity not in enabled:
            continue
        lat, lon = position(identity, "lat"), position(identity, "lon")
        fleet_roots.append({"driver_id": identity, "lat": lat, "lon": lon})
        schedule(0, Register(identity, lat, lon))
        schedule(
            1_000_000 + i * 1_000_000 // scenario.drivers,
            Heartbeat(identity),
        )
    for identity, trip in trips.items():
        if identity not in enabled:
            continue
        at_us = trip["at_us"]
        event = Ride(identity, identity, trip["pickup_lat"], trip["pickup_lon"])
        schedule(at_us, event)
        if keyed(scenario.seed, identity, "duplicate") < scenario.duplicate_rate:
            schedule(at_us + 20_000, event)
    if scenario.surge:
        schedule(1_000_000, PriceTick())

    def frame():
        snapshot = actor.snapshot()
        snapshot.pop("internal", None)
        snapshot["stats"] = {
            "drivers": len(actor.drivers),
            "committed": len(actor.assignments),
            "demand": len(demand),
            "active": sum(a.status == "active" for a in actor.assignments.values()),
            "idle": sum(
                d.online
                and not d.hold_id
                and not d.assignment_id
                and actor.now_us - d.seen_us <= actor.config.freshness_us
                for d in actor.drivers.values()
            ),
        }
        visible_limit = 32 if routing else 500
        snapshot["visible_driver_limit"] = visible_limit
        snapshot["drivers"] = snapshot["drivers"][:visible_limit]
        visible = {d["driver_id"] for d in snapshot["drivers"]}
        snapshot["holds"] = [h for h in snapshot["holds"] if h["driver_id"] in visible]
        snapshot["assignments"] = [
            a
            for a in snapshot["assignments"]
            if a["status"] == "active" and a["driver_id"] in visible
        ]
        needed = {a["request_id"] for a in snapshot["assignments"]}
        needed.update(r["request_id"] for r in snapshot["requests"][-200:])
        snapshot["requests"] = [r for r in snapshot["requests"] if r["request_id"] in needed]
        snapshot["journeys"] = [
            j.frame(actor.now_us) for identity, j in sorted(motion.items()) if identity in visible
        ]
        snapshot["multiplier"] = controller.multiplier
        cells = sorted(
            {value[2] for identity, value in actor.index.positions.items() if identity in visible}
        )
        snapshot["cells"] = [
            {"id": hex(cell), "boundary": h3.cell_to_boundary(cell)} for cell in cells
        ]
        return snapshot

    fault_counts = Counter()
    while heap:
        at_us, _, event = heapq.heappop(heap)
        if len(recorder.tape) >= 2_000_000:
            recorder.fail(Violation("STORM", "two million event budget exceeded"), "harness")
        if isinstance(event, PriceTick):
            idle = sum(
                d.online
                and not d.hold_id
                and not d.assignment_id
                and at_us - d.seen_us <= actor.config.freshness_us
                for d in actor.drivers.values()
            )
            multiplier = controller.tick(arrivals, idle, 1)
            pricing.append(
                {"at_us": at_us, "multiplier": multiplier, "arrivals": arrivals, "idle": idle}
            )
            arrivals = 0
            if at_us + 1_000_000 <= scenario.duration_us:
                schedule(at_us + 1_000_000, PriceTick())
            continue
        if isinstance(event, Ride) and event.request_id not in demand:
            trip = trips[event.request_id]
            path = (
                recorder.route(
                    (trip["pickup_lat"], trip["pickup_lon"]),
                    (trip["dropoff_lat"], trip["dropoff_lon"]),
                    event.request_id,
                    at_us,
                )
                if routing
                else None
            )
            route_available = routing is None or path is not None
            if route_available:
                arrivals += 1
            if path is not None:
                occupied_paths[event.request_id] = path
            admitted = (
                keyed(scenario.seed, event.request_id, "willingness")
                < controller.multiplier**-scenario.price_elasticity
            )
            demand[event.request_id] = {
                "at_us": at_us,
                "multiplier": controller.multiplier,
                "outcome": "route_unavailable"
                if not route_available
                else "pending"
                if admitted
                else "price_balked",
            }
        if isinstance(event, Ride) and demand[event.request_id]["outcome"] in {
            "price_balked",
            "route_unavailable",
        }:
            continue
        if isinstance(event, Finish):
            driver = actor.drivers[event.driver_id]
            if driver.assignment_id != event.assignment_id:
                continue
            journey = motion.pop(driver.driver_id)
            if scenario.movement != "static":
                recorder.apply(
                    Ping(
                        driver.driver_id,
                        driver.session,
                        driver.seq + 1,
                        journey.dropoff_lat,
                        journey.dropoff_lon,
                    ),
                    at_us,
                )
            event = Complete(driver.driver_id, driver.session, event.assignment_id)
        heartbeat = isinstance(event, Heartbeat)
        if heartbeat:
            driver = actor.drivers[event.driver_id]
            journey = motion.get(driver.driver_id)
            lat, lon = (
                journey.position(at_us)
                if journey and scenario.movement != "static"
                else (driver.lat, driver.lon)
            )
            event = Ping(driver.driver_id, driver.session, driver.seq + 1, lat, lon)
        effects = recorder.apply(event, at_us)
        if heartbeat and (
            at_us < scenario.duration_us or actor.drivers[event.driver_id].assignment_id
        ):
            driver = actor.drivers[event.driver_id]
            schedule(
                at_us + 1_000_000,
                Heartbeat(driver.driver_id),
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
                trip = trips[data["request_id"]]
                pickup_us = at_us + data["pickup_ms"] * 1000
                occupied_path = occupied_paths.get(data["request_id"])
                pickup_path = (
                    recorder.route(
                        (driver.lat, driver.lon),
                        (trip["pickup_lat"], trip["pickup_lon"]),
                        data["request_id"],
                        at_us,
                        required=True,
                    )
                    if routing
                    else None
                )
                trip_us = (
                    occupied_path.duration_us
                    if occupied_path is not None and scenario.occupied_time == "model"
                    else trip["duration_us"]
                )
                journey = Journey(
                    data["assignment_id"],
                    data["request_id"],
                    driver.driver_id,
                    at_us,
                    pickup_us,
                    pickup_us + trip_us,
                    driver.lat,
                    driver.lon,
                    trip["pickup_lat"],
                    trip["pickup_lon"],
                    trip["dropoff_lat"],
                    trip["dropoff_lon"],
                    pickup_path,
                    occupied_path,
                )
                motion[driver.driver_id] = journey
                journeys.append(journey)
                schedule(journey.end_us, Finish(driver.driver_id, journey.assignment_id))
            elif isinstance(effect, Send) and effect.kind == "Result":
                identity = effect.data.get("request_id")
                if identity in demand and identity not in actor.requests:
                    demand[identity]["outcome"] = effect.data["status"]
        if (
            capture_frames
            and len(frames) < 119
            and at_us >= next_frame
            and (not heap or heap[0][0] > at_us)
        ):
            frames.append(frame())
            next_frame = at_us + frame_interval
    recorder.finalize()
    if capture_frames:
        frames.append(frame())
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
        "frame_interval_us": frame_interval,
        "final_state": actor.snapshot(),
        "routing": recipe.get("routing"),
        "routing_stats": dict(routing.stats) if routing else {},
        "routing_model": {
            "graph_hash": routing.spec["graph"]["graph_hash"],
            "fingerprint": routing.fingerprint,
            "profile": asdict(routing.profile),
            "occupied_time": scenario.occupied_time,
        }
        if routing
        else None,
        "metrics": summarize(actor, demand, journeys, scenario.duration_us),
        "workload_hash": hashlib.sha256(
            canonical(
                {
                    "fleet": fleet_roots,
                    "trips": [t for identity, t in trips.items() if identity in enabled],
                }
            )
        ).hexdigest(),
        "dataset": {k: v for k, v in recipe.get("workload", {}).items() if k != "trips"},
        "demand": demand,
        "pricing": pricing,
        "movement_model": (
            "road-network paths; occupied duration: " + scenario.occupied_time
            if routing
            else "straight-line pickup at configured speed; occupied leg uses trip duration; "
            "idle waits at dropoff"
            if scenario.movement == "linear"
            else "static position control"
        ),
    }


def replay(artifact: dict) -> dict:
    if artifact.get("schema_version") != 1:
        raise ValueError("unsupported replay schema")
    from hexfare.sim.recipe import actor_for

    recorder = Recorder(actor_for(None, artifact["config"], artifact.get("routing")))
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
