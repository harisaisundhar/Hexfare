"""Directed mutants isolated from the serving runtime.

Each finding includes the actual ingress schedule and an unmutated control.
These are small targeted demonstrations, not a claim of a ten-bug corpus.
"""

from hexfare.core.dispatch import Dispatcher
from hexfare.core.events import Accept, Ping, Register, Ride
from hexfare.core.model import record
from hexfare.sim.checks import Violation
from hexfare.sim.world import Recorder


class ExpiredAccept(Dispatcher):
    def _accept(self, ev):
        hold = self.holds.get(ev.hold_id)
        if hold is not None:
            hold.expires_us = self.now_us + 1
        super()._accept(ev)


class UnfencedSession(Dispatcher):
    def _driver(self, identity, session):
        return self.drivers.get(identity)


def run_case(actor, case):
    recorder = Recorder(actor)
    if case == "expired_accept":
        recorder.apply(Register("d", 40.75, -73.98), 0)
        recorder.apply(Ride("r", "r", 40.75, -73.98), 1)
        hold = actor.drivers["d"].hold_id
        expires = actor.holds[hold].expires_us
        recorder.apply(Accept("d", 1, hold), expires)
        if actor.assignments:
            raise Violation("LIVE_HOLD_REQUIRED", "acceptance committed at its expiry")
    else:
        recorder.apply(Register("d", 40.75, -73.98), 0)
        recorder.apply(Register("d", 40.75, -73.98), 1)
        before = record(actor.drivers["d"])
        recorder.apply(Ping("d", 1, 999, 0, 0), 2)
        if record(actor.drivers["d"]) != before:
            raise Violation("SESSION_FENCE", "a replaced session changed driver state")
    return recorder


def corpus():
    rows = []
    for identity, mutant, expected in [
        ("expired_accept", ExpiredAccept, "LIVE_HOLD_REQUIRED"),
        ("stale_session", UnfencedSession, "SESSION_FENCE"),
    ]:
        fingerprints = []
        for _ in range(3):
            try:
                run_case(mutant(), identity)
                fingerprints.append(None)
            except Violation as exc:
                fingerprints.append(exc.code)
        control = run_case(Dispatcher(), identity)
        rows.append(
            {
                "id": identity,
                "expected": expected,
                "detected": fingerprints == [expected] * 3,
                "replay_fingerprints": fingerprints,
                "control": "clean",
                "control_trace_hash": control.hexdigest(),
                "schedule": [{"at_us": r["at_us"], "event": r["event"]} for r in control.tape],
            }
        )
    return {
        "schema_version": 1,
        "cases": rows,
        "detected": sum(r["detected"] for r in rows),
        "required": len(rows),
    }
