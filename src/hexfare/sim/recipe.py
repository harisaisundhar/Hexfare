"""Allowlisted recipes. Generated IDs always come from the candidate's effects."""

from hexfare.core.dispatch import Dispatcher
from hexfare.core.events import Accept, Ping, Register, Ride, decode_event, encode_event
from hexfare.core.model import Config
from hexfare.sim.world import CapturedFailure, Recorder, Scenario, run_scenario

CASES = {"expired_accept": "LIVE_HOLD_REQUIRED", "stale_session": "SESSION_FENCE"}


def directed(case: str, padding: int = 6) -> dict:
    if case not in CASES or not 0 <= padding <= 100:
        raise ValueError("unknown directed case or invalid padding")
    roots = []

    def add(identity, group, at, event=None, **extra):
        roots.append(
            {
                "id": identity,
                "group": group,
                "at_us": at,
                **({"event": encode_event(event)} if event else extra),
            }
        )

    add("register", "target", 0, Register("d", 40.75, -73.98))
    for i in range(padding):
        add(f"noise-register-{i}", f"noise-{i}", 0, Register(f"noise-{i}", 41, -73))
        add(f"noise-ride-{i}", f"noise-{i}", 1, Ride(f"noise-r{i}", f"noise-r{i}", 41, -73))
    if case == "expired_accept":
        add("ride", "target", 2, Ride("r", "r", 40.75, -73.98))
        add("accept", "target", 3, action="accept_at_expiry", driver_id="d", request_id="r")
    else:
        add("replace", "target", 2, Register("d", 40.75, -73.98))
        add("ping", "target", 3, Ping("d", 1, 999, 0, 0))
    return {
        "schema_version": 1,
        "kind": "directed",
        "mutation_id": case,
        "config": {},
        "roots": roots,
        "enabled_groups": sorted({r["group"] for r in roots}),
    }


def actor_for(mutation_id, config, routing=None):
    from hexfare.sim.bugs import ExpiredAccept, UnfencedSession

    registry = {None: Dispatcher, "expired_accept": ExpiredAccept, "stale_session": UnfencedSession}
    if mutation_id not in registry:
        raise ValueError("unknown mutation ID")
    if routing is not None:
        from hexfare.routing.road import RoadRouter

        routing = RoadRouter(routing)
    return registry[mutation_id](Config(**config), routing=routing)


def validate(recipe):
    if recipe.get("schema_version") != 1 or recipe.get("kind") not in {
        "directed",
        "synthetic",
        "historical",
    }:
        raise ValueError("unsupported reduction recipe")
    if recipe["mutation_id"] not in {None, *CASES}:
        raise ValueError("unknown mutation ID")
    config = Config(**recipe["config"])
    if config.routing_hash:
        from hexfare.routing.road import RoadRouter

        if RoadRouter(recipe.get("routing", {})).fingerprint != config.routing_hash:
            raise ValueError("recipe road model fingerprint mismatch")
    elif recipe.get("routing") is not None:
        raise ValueError("unbound road model")
    enabled = recipe["enabled_groups"]
    if not isinstance(enabled, list) or any(not isinstance(g, str) for g in enabled):
        raise ValueError("invalid root mask")
    if len(set(enabled)) != len(enabled):
        raise ValueError("duplicate root group")
    if recipe["kind"] in {"synthetic", "historical"}:
        scenario = Scenario(**recipe["scenario"])
        if recipe["kind"] == "historical":
            from hexfare.data.trips import validate_workload

            trips = validate_workload(recipe["workload"])
            if (
                len(trips) != scenario.riders
                or recipe["workload"]["duration_us"] != scenario.duration_us
            ):
                raise ValueError("historical scenario dimensions differ from dataset")
            requests = {t.request_id for t in trips}
        else:
            requests = {f"r{i:06}" for i in range(scenario.riders)}
        available = {f"d{i:05}" for i in range(scenario.drivers)} | requests
        if not set(enabled) <= available:
            raise ValueError("unknown root group")
        return
    roots = recipe["roots"]
    if len(roots) > 1000 or len({r["id"] for r in roots}) != len(roots):
        raise ValueError("invalid recipe roots")
    if not set(enabled) <= {r["group"] for r in roots}:
        raise ValueError("unknown root group")


def evaluate(recipe: dict, *, control=False, materialize=True) -> dict:
    validate(recipe)
    recipe = {**recipe, "mutation_id": None if control else recipe["mutation_id"]}
    if recipe["kind"] in {"synthetic", "historical"}:
        try:
            execution = run_scenario(recipe)
            result = {**execution, "outcome": "CLEAN", "failure": None}
        except CapturedFailure as exc:
            result = _result(exc.recorder, recipe)
    else:
        result = _directed(recipe)
    if materialize and "tape" in result:
        tape = result["tape"]
        try:
            result["tape"] = list(tape)
        finally:
            tape.close()
    return result


def _directed(recipe):
    roots = recipe["roots"]
    enabled = set(recipe["enabled_groups"])
    recorder = Recorder(
        actor_for(recipe["mutation_id"], recipe["config"], recipe.get("routing")), recipe=recipe
    )
    outcome = "CLEAN"
    try:
        for _, root in sorted(enumerate(roots), key=lambda pair: (pair[1]["at_us"], pair[0])):
            if root["group"] not in enabled:
                continue
            at = root["at_us"]
            if "event" in root:
                if root["event"].get("type") not in {"Register", "Ride", "Ping"}:
                    raise ValueError("unsupported directed root event")
                event = decode_event(root["event"])
            elif root.get("action") == "accept_at_expiry":
                driver = recorder.actor.drivers.get(root["driver_id"])
                if not driver or not driver.hold_id:
                    recorder.tape.close()
                    return {"outcome": "UNRESOLVED", "reason": "missing hold dependency"}
                hold = recorder.actor.holds[driver.hold_id]
                if hold.request_id != root["request_id"]:
                    recorder.tape.close()
                    return {"outcome": "UNRESOLVED", "reason": "wrong hold dependency"}
                at = hold.expires_us
                event = Accept(driver.driver_id, driver.session, hold.hold_id)
            else:
                raise ValueError("unknown recipe action")
            recorder.apply(event, at)
    except CapturedFailure:
        outcome = "FAILURE"
    return _result(recorder, recipe, outcome)


def _result(recorder, recipe, outcome="FAILURE"):
    failure = recorder.failure
    if failure:
        failure = {**failure, "mutation_id": recipe["mutation_id"]}
    return {
        "outcome": outcome,
        "failure": failure,
        "tape": recorder.tape,
        "trace_hash": recorder.hexdigest(),
        "trace_limits": recorder.tape.limits,
    }


def fingerprint(failure):
    if failure is None:
        return None
    return {k: v for k, v in failure.items() if k != "detail"}
