"""Crash recovery and epoch fencing at the durable shard boundary."""

import asyncio
import multiprocessing
import sqlite3

import pytest

from hexfare.cluster.durable import DurableShard
from hexfare.cluster.fence import AuthorityFence
from hexfare.cluster.ledger import Fenced, Ledger
from hexfare.cluster.ownership import ShardMap
from hexfare.core.events import Accept, Ping, Register, Ride, Timer
from hexfare.core.model import Config
from hexfare.server.host import Host


def _handoff_worker(path, node, channel):
    ledger = Ledger(path)
    shard = DurableShard(ledger, "s0", node=node)
    if node == "node-a":
        shard.step(Register("d", 40.75, -73.98), 1)
        shard.step(Ride("handoff-ride", "rider", 40.75, -73.98), 2)
        hold = next(iter(shard.holds))
        shard.step(Accept("d", 1, hold), 3)
        channel.send(shard.epoch)
        channel.recv()
        try:
            shard.step(Ping("d", 1, 1, 40.75, -73.98), 4)
        except Fenced:
            channel.send("fenced")
        else:
            channel.send("accepted")
    else:
        channel.send((shard.placement_version, len(shard.drivers), len(shard.assignments)))
    ledger.close()
    channel.close()


def test_identity_owner_is_stable_across_location_and_membership_order():
    first = ShardMap(1, ("west", "east", "north"))
    reordered = ShardMap(1, ("north", "west", "east"))
    for identity in ("d-1", "d-2", "d-3", "d-4"):
        assert first.owner("driver", identity) == reordered.owner("driver", identity)
    expanded = ShardMap(2, (*first.members, "south"))
    for identity in map(str, range(1000)):
        old = first.owner("driver", identity)
        assert expanded.owner("driver", identity) in {old, "south"}


def test_replay_preserves_commit_and_fences_old_epoch(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    first_ledger = Ledger(path)
    first = DurableShard(first_ledger, "s0")
    first.step(Register("d", 40.75, -73.98), 1)
    first.step(Ping("d", 1, 1, 40.75, -73.98), 2)
    offer = first.step(Ride("r", "customer", 40.75, -73.98), 3)
    hold = next(effect.data["hold_id"] for effect in offer if effect.kind == "Offer")
    first.step(Accept("d", 1, hold), 4)
    committed = first.snapshot()
    assert len(committed["assignments"]) == 1

    second_ledger = Ledger(path)
    second = DurableShard(second_ledger, "s0")
    assert second.snapshot() == committed
    assert second.epoch == first.epoch + 1
    with pytest.raises(Fenced):
        first.step(Ping("d", 1, 2, 40.75, -73.98), 5)
    assert first.poisoned
    assert second.snapshot()["assignments"] == committed["assignments"]
    assert len(list(second_ledger.history("s0"))) == 4
    first_ledger.close()
    second_ledger.close()


def test_pending_hold_timer_restored_and_duplicate_request_is_idempotent(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    before = Ledger(path)
    shard = DurableShard(before, "s0")
    shard.step(Register("d", 40.75, -73.98), 1)
    shard.step(Ride("r", "customer", 40.75, -73.98), 2)
    hold = next(iter(shard.holds.values()))
    before.close()

    after = Ledger(path)
    recovered = DurableShard(after, "s0")
    assert Host(recovered).now_us() >= recovered.now_us
    schedules = recovered.pending_schedules()
    assert {(s.kind, s.identity) for s in schedules} == {
        ("hold", hold.hold_id),
        ("request", "r"),
    }
    recovered.step(Timer("hold", hold.hold_id), hold.expires_us)
    assert not recovered.holds
    assert recovered.requests["r"].status == "no_supply"
    recovered.step(Ride("r", "customer", 40.75, -73.98), hold.expires_us + 1)
    assert len(recovered.requests) == 1
    after.close()


def test_rejected_command_does_not_poison_durable_shard(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    shard = DurableShard(ledger, "s0")
    with pytest.raises(ValueError):
        shard.step(Register("d", 100.0, 0.0), 1)
    assert not shard.poisoned
    shard.step(Register("d", 40.75, -73.98), 2)
    assert len(list(ledger.history("s0"))) == 1
    ledger.close()


def test_live_host_reopens_durable_assignment(tmp_path):
    path = tmp_path / "ledger.sqlite3"

    async def exercise():
        ledger = Ledger(path)
        host = Host(DurableShard(ledger, "s0"))
        host.spawn(host.consume())
        await host.submit(Register("d", 40.75, -73.98))
        await host.submit(Ride("r", "customer", 40.75, -73.98))
        hold = next(iter(host.actor.holds.values()))
        await host.submit(Accept("d", 1, hold.hold_id))
        assignment = next(iter(host.actor.assignments.values()))
        await host.close()
        ledger.close()

        reopened = Ledger(path)
        recovered = Host(DurableShard(reopened, "s0"))
        assert recovered.actor.assignments[assignment.assignment_id] == assignment
        assert recovered.actor.requests["r"].status == "committed"
        assert recovered.now_us() >= recovered.actor.now_us
        await recovered.close()
        reopened.close()

    asyncio.run(exercise())


def test_recovery_rejects_changed_config_or_divergent_state(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    ledger = Ledger(path)
    shard = DurableShard(ledger, "s0")
    shard.step(Register("d", 40.75, -73.98), 1)
    with pytest.raises(ValueError, match="configuration"):
        DurableShard(ledger, "s0", Config(radius_m=500))
    ledger.db.execute("UPDATE ingress SET state_digest=? WHERE shard='s0'", ("0" * 64,))
    with pytest.raises(ValueError, match="diverged"):
        DurableShard(ledger, "s0")
    ledger.close()


def test_old_ledger_schema_fails_closed(tmp_path):
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE ingress(shard TEXT, seq INTEGER, command TEXT)")
    db.execute("CREATE TABLE epochs(shard TEXT, epoch INTEGER, holder TEXT)")
    db.close()
    with pytest.raises(RuntimeError, match="predates verified replay"):
        Ledger(path)


def test_operator_handoff_fences_old_node_and_replays_on_target(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    old_ledger = Ledger(path)
    old = DurableShard(old_ledger, "s0", node="node-a")
    old.step(Register("d", 40.75, -73.98), 1)
    committed = old.snapshot()
    control = Ledger(path)
    with pytest.raises(Fenced):
        control.handoff("s0", expected_epoch=old.epoch - 1, from_node="node-a", to_node="node-b")
    version = control.handoff("s0", expected_epoch=old.epoch, from_node="node-a", to_node="node-b")
    assert version == 2
    with pytest.raises(Fenced):
        old.step(Ping("d", 1, 1, 40.75, -73.98), 2)
    with pytest.raises(Fenced):
        old.snapshot()
    with pytest.raises(Fenced):
        DurableShard(old_ledger, "s0", node="node-a")
    target = DurableShard(control, "s0", node="node-b")
    assert target.placement_version == 2
    assert target.snapshot()["drivers"] == committed["drivers"]
    target.step(Ping("d", 1, 1, 40.75, -73.98), 2)
    assert len(list(control.history("s0"))) == 2
    old_ledger.close()
    control.close()


def test_request_coordinator_survives_map_change_and_retries(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    first = ShardMap(1, ("s0", "s1"))
    expanded = ShardMap(2, ("s0", "s1", "s2"))
    request = Ride("req", "rider", 40.75, -73.98)
    owner, version = ledger.route_request(request, first)
    assert version == 1
    assert owner == first.owner("request", "req")
    assert ledger.route_request(request, expanded) == (owner, version)
    with pytest.raises(ValueError, match="different payload"):
        ledger.route_request(Ride("req", "rider", 40.76, -73.98), expanded)
    ledger.close()


def test_handoff_between_real_processes(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    old = ctx.Process(target=_handoff_worker, args=(path, "node-a", child))
    old.start()
    assert parent.poll(10)
    epoch = parent.recv()
    control = Ledger(path)
    assert control.handoff("s0", expected_epoch=epoch, from_node="node-a", to_node="node-b") == 2
    parent.send("continue")
    assert parent.poll(10)
    assert parent.recv() == "fenced"
    old.join(10)
    assert old.exitcode == 0
    parent.close()
    child.close()

    parent, child = ctx.Pipe()
    target = ctx.Process(target=_handoff_worker, args=(path, "node-b", child))
    target.start()
    assert parent.poll(10)
    assert parent.recv() == (2, 1, 1)
    target.join(10)
    assert target.exitcode == 0
    parent.close()
    child.close()
    control.close()


def test_client_fence_rejects_older_epoch_after_reconnect():
    fence = AuthorityFence()
    assert fence.observe("s0", 1, 1)
    assert fence.observe("s0", 1, 2)
    assert not fence.observe("s0", 1, 1)
    assert fence.observe("s0", 2, 4)
    assert not fence.observe("s0", 1, 99)
    assert fence.observe("s1", 1, 1)


def test_effects_are_atomic_with_ingress_and_ack_is_fenced(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    first_ledger = Ledger(path)
    first = DurableShard(first_ledger, "s0")
    first.step(Register("d", 40.75, -73.98), 1)
    first.step(Ride("r", "rider", 40.75, -73.98), 2)
    effects = first_ledger.pending_effects("s0", "driver", "d")
    assert [effect["kind"] for effect in effects] == ["Offer"]
    other = Ledger(path)
    second = DurableShard(other, "s0")
    with pytest.raises(Fenced):
        first_ledger.acknowledge_effect(
            "s0", first.holder, first.epoch, effects[0]["seq"], effects[0]["ordinal"]
        )
    other.acknowledge_effect(
        "s0", second.holder, second.epoch, effects[0]["seq"], effects[0]["ordinal"]
    )
    assert other.pending_effects("s0", "driver", "d") == []
    first_ledger.close()
    other.close()


def test_recovery_refuses_monotonic_clock_discontinuity(tmp_path):
    import time

    ledger = Ledger(tmp_path / "ledger.sqlite3")
    shard = DurableShard(ledger, "s0")
    shard.step(Register("d", 40.75, -73.98), 1)
    ledger.db.execute("UPDATE ingress SET clock_ns=?", (time.monotonic_ns() + 10**12,))
    with pytest.raises(RuntimeError, match="clock reset"):
        DurableShard(ledger, "s0")
    ledger.close()


def test_global_retry_cancellation_is_durable_and_actor_bound(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    ledger = Ledger(path)
    request = Ride("cancelled-retry", "r", 40.75, -73.98)
    ledger.route_request(request, ShardMap(1, ("s0", "s1")))
    ledger.begin_retry(request)
    with pytest.raises(ValueError, match="unknown request"):
        ledger.cancel_retry(request.request_id, "someone-else")
    assert not ledger.retry_cancelled(request.request_id)
    ledger.cancel_retry(request.request_id, "r")
    ledger.close()
    reopened = Ledger(path)
    assert reopened.retry_cancelled(request.request_id)
    reopened.close()
