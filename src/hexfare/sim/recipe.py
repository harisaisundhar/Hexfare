"""Allowlisted directed recipes. Generated IDs come from the candidate's effects."""

from hexfare.core.dispatch import Dispatcher
from hexfare.core.events import Accept, Ping, Register, Ride, decode_event, encode_event
from hexfare.core.model import Config
from hexfare.sim.world import CapturedFailure, Recorder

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


def actor_for(mutation_id, config):
    from hexfare.sim.bugs import ExpiredAccept, UnfencedSession

    registry = {None: Dispatcher, "expired_accept": ExpiredAccept, "stale_session": UnfencedSession}
    if mutation_id not in registry:
        raise ValueError("unknown mutation ID")
    return registry[mutation_id](Config(**config))


def evaluate(recipe: dict, *, control=False) -> dict:
    if recipe.get("schema_version") != 1 or recipe.get("kind") != "directed":
        raise ValueError("unsupported reduction recipe")
    roots = recipe["roots"]
    if len(roots) > 1000 or len({r["id"] for r in roots}) != len(roots):
        raise ValueError("invalid recipe roots")
    enabled = set(recipe["enabled_groups"])
    if not enabled <= {r["group"] for r in roots}:
        raise ValueError("unknown root group")
    recorder = Recorder(actor_for(None if control else recipe["mutation_id"], recipe["config"]))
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
                    return {"outcome": "UNRESOLVED", "reason": "missing hold dependency"}
                hold = recorder.actor.holds[driver.hold_id]
                if hold.request_id != root["request_id"]:
                    return {"outcome": "UNRESOLVED", "reason": "wrong hold dependency"}
                at = hold.expires_us
                event = Accept(driver.driver_id, driver.session, hold.hold_id)
            else:
                raise ValueError("unknown recipe action")
            recorder.apply(event, at)
    except CapturedFailure:
        outcome = "FAILURE"
    failure = recorder.failure
    if failure:
        failure = {**failure, "mutation_id": None if control else recipe["mutation_id"]}
    return {
        "outcome": outcome,
        "failure": failure,
        "tape": recorder.tape,
        "trace_hash": recorder.hexdigest(),
    }


def fingerprint(failure):
    if failure is None:
        return None
    return {k: v for k, v in failure.items() if k != "detail"}
