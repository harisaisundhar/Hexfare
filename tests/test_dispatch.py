"""Small regression suite for the promises most expensive to get wrong."""

import random

import pytest

from hexfare.core.dispatch import Dispatcher
from hexfare.core.effects import Schedule, Send, Solve
from hexfare.core.events import Accept, BatchFailed, Cancel, Complete, Ping, Register, Ride, Timer
from hexfare.core.model import Config
from hexfare.geo.index import SpatialIndex, distance_m
from hexfare.sim.checks import check
from hexfare.sim.world import Scenario, replay, simulate


def offered(actor, request="r", at=1):
    effects = actor.step(Ride(request, request, 40.75, -73.98), at)
    return next(e.data["hold_id"] for e in effects if isinstance(e, Send) and e.kind == "Offer")


def city():
    actor = Dispatcher()
    actor.step(Register("d", 40.75, -73.98), 0)
    return actor


def test_commit_outlives_hold_and_ping_cannot_release():
    actor = city()
    hold = offered(actor)
    actor.step(Accept("d", 1, hold), 2)
    trip = actor.drivers["d"].assignment_id
    actor.step(Ping("d", 1, 10, 40.751, -73.981), 3)
    actor.step(Timer("hold", hold), 10_000_000)
    assert actor.drivers["d"].assignment_id == trip
    actor.step(Ride("other", "other", 40.75, -73.98), 10_000_001)
    assert actor.requests["other"].status == "no_supply"
    actor.step(Complete("d", 1, trip), 10_000_002)
    check(actor)


def test_expiry_equality_and_old_timer():
    actor = city()
    hold = offered(actor)
    actor.step(Accept("d", 1, hold), actor.holds[hold].expires_us)
    assert not actor.assignments
    new_hold = offered(actor, "r2", actor.now_us + 1)
    actor.step(Timer("hold", hold), actor.now_us + 1)
    assert actor.drivers["d"].hold_id == new_hold


def test_retries_session_fencing_and_cancel():
    actor = city()
    hold = offered(actor)
    actor.step(Accept("d", 1, hold), 2)
    actor.step(Ride("r", "r", 40.75, -73.98), 3)
    assert len(actor.assignments) == 1
    actor.step(Register("d", 40.75, -73.98), 4)
    actor.step(Ping("d", 1, 999, 0, 0), 5)
    assert actor.drivers["d"].lat == 40.75
    actor.step(Cancel("r", "r"), 6)
    assert actor.drivers["d"].assignment_id is None
    check(actor)


def test_search_matches_brute_force():
    rng = random.Random(42)
    index = SpatialIndex()
    points = {
        str(i): (40.75 + rng.uniform(-0.03, 0.03), -73.98 + rng.uniform(-0.03, 0.03))
        for i in range(150)
    }
    for identity, (lat, lon) in points.items():
        index.update(identity, lat, lon)
    for radius in (100, 1000, 2000, 3000):
        actual = index.query(40.751, -73.987, radius)
        expected = sorted(
            (round(d * 1000), identity)
            for identity, point in points.items()
            if (d := distance_m(40.751, -73.987, *point)) <= radius
        )
        assert actual == expected


def test_duplicate_accept_and_failed_solver_do_not_create_or_strand_work():
    actor = city()
    hold = offered(actor)
    actor.step(Accept("d", 1, hold), 2)
    original = actor.drivers["d"].assignment_id
    replies = actor.step(Accept("d", 1, hold), 3)
    assert len(actor.assignments) == 1
    assert replies[0].data["assignment_id"] == original
    batch = Dispatcher(Config(policy="batch"))
    batch.step(Register("d", 40.75, -73.98), 0)
    timers = batch.step(Ride("r", "r", 40.75, -73.98), 1)
    timer = next(e for e in timers if isinstance(e, Schedule) and e.kind == "batch")
    jobs = batch.step(Timer(timer.kind, timer.identity), timer.at_us)
    job = next(e for e in jobs if isinstance(e, Solve))
    batch.step(BatchFailed(job.job_id, "test failure"), timer.at_us + 1)
    assert batch.requests["r"].status == "unavailable"
    assert not batch._jobs
    assert batch.step(Timer(timer.kind, timer.identity), timer.at_us + 2) == []


@pytest.mark.parametrize("policy", ["greedy", "batch"])
def test_simulation_and_recorded_replay(policy):
    result = simulate(Scenario(drivers=8, riders=10, duration_us=3_000_000), Config(policy=policy))
    assert replay(result)["verified"]
    assert (
        result["trace_hash"]
        == simulate(Scenario(drivers=8, riders=10, duration_us=3_000_000), Config(policy=policy))[
            "trace_hash"
        ]
    )
