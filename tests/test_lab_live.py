"""Focused live-workspace boundaries: honest views and real process recovery."""

import asyncio
import json
import time
from collections import deque

import pytest

from hexfare.cluster.durable import DurableShard
from hexfare.cluster.ledger import Ledger
from hexfare.cluster.worker import MAX_IPC_BYTES, _inspection
from hexfare.core.dispatch import Dispatcher
from hexfare.core.events import Accept, Complete, Ping, Register, Ride
from hexfare.lab.live import Sessions
from hexfare.server.host import Host


def test_live_projection_uses_global_totals_and_creation_order():
    actor = Dispatcher()
    actor.step(Register("d", 40.75, -73.98), 0)
    for index in range(601):
        identity = f"r{600 - index:04}"
        actor.step(Ride(identity, "rider", 40.75, -73.98), index * 3 + 1)
        driver = actor.drivers["d"]
        actor.step(Accept("d", driver.session, driver.hold_id), index * 3 + 2)
        actor.step(Complete("d", driver.session, driver.assignment_id), index * 3 + 3)
    frame = Host(actor).projection()
    assert frame["stats"]["committed"] == 601
    assert frame["stats"]["requests"] == 601
    assert len(frame["requests"]) == 500
    assert frame["requests"][-1]["request_id"] == "r0000"
    assert frame["sampled"] is True
    assert actor.snapshot()["requests"][0]["request_id"] == "r0000"


def test_inspection_rpc_is_read_only_and_bounded(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    try:
        actor = DurableShard(ledger, "s0")
        actor.step(Register("d", 40.75, -73.98), 0)
        actor.step(Ride("a", "rider", 40.75, -73.98), 1)
        before = actor.next_seq
        summary = _inspection(actor, ledger, "s0", 2, {})
        events = _inspection(actor, ledger, "s0", 2, {"resource": "events", "request_id": "a"})
        assert summary["stats"]["requests"] == 1
        assert summary["authority_epoch"] == actor.epoch
        assert events["items"][0]["event"]["type"] == "Ride"
        assert len(json.dumps(events).encode()) < MAX_IPC_BYTES
        assert actor.next_seq == before
    finally:
        ledger.close()


def test_worker_request_timeline_includes_completion_without_prefix_collision(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    try:
        actor = DurableShard(ledger, "s0")
        actor.step(Register("d", 40.75, -73.98), 0)
        actor.step(Ride("r1", "rider", 40.75, -73.98), 1)
        actor.step(Accept("d", 1, actor.drivers["d"].hold_id), 2)
        actor.step(Complete("d", 1, actor.drivers["d"].assignment_id), 3)
        actor.step(Ride("r10", "rider", 40.75, -73.98), 4)
        result = _inspection(actor, ledger, "s0", 4, {"resource": "events", "request_id": "r1"})
        assert [row["event"]["type"] for row in result["items"]] == ["Ride", "Accept", "Complete"]
        assert all(row["request_ids"] == ["r1"] for row in result["items"])
    finally:
        ledger.close()


def test_host_managed_and_attached_timelines_link_complete_exactly(tmp_path):
    from hexfare.server.viewer import AttachedAuthority

    async def exercise():
        host = Host()
        host.spawn(host.consume())
        try:
            await host.submit(Register("d", 40.75, -73.98))
            await host.submit(Ride("r1", "rider", 40.75, -73.98))
            await host.submit(Accept("d", 1, host.actor.drivers["d"].hold_id))
            await host.submit(Complete("d", 1, host.actor.drivers["d"].assignment_id))
            await host.submit(Ride("r10", "rider", 40.75, -73.98))
            history = list(host.history)
            complete = next(row for row in history if row["event"]["type"] == "Complete")
            assert complete["request_ids"] == ["r1"]
            attached = AttachedAuthority(host, asyncio.get_running_loop())
            result = await attached._events(attached.initial_id, "r1", "", 0, 100)
            assert [row["event"]["type"] for row in result["items"]] == [
                "Ride",
                "Accept",
                "Complete",
            ]
            return history
        finally:
            await host.close()

    history = asyncio.run(exercise())
    sessions = Sessions(tmp_path)
    try:
        sessions._sessions["retained"] = {
            "inactive": True,
            "descriptor": {"id": "retained"},
            "history": deque(history),
        }
        rows = sessions.events("retained", request_id="r1")["items"]
        assert [row["event"]["type"] for row in rows] == ["Ride", "Accept", "Complete"]
    finally:
        sessions._sessions.clear()
        sessions.close()


def test_session_input_validation_and_interrupted_catalog(tmp_path):
    sessions = Sessions(tmp_path)
    try:
        with pytest.raises(ValueError, match="fleet"):
            sessions.start({"drivers": -1})
        with pytest.raises(ValueError, match="greedy"):
            sessions.start({"mode": "durable", "policy": "batch"})
        assert sessions.list() == []
    finally:
        sessions.close()


@pytest.mark.parametrize("mode", ["ephemeral", "durable"])
def test_managed_single_authority_health_and_restart(tmp_path, mode):
    pytest.importorskip("websockets")
    sessions = Sessions(tmp_path)
    try:
        session = sessions.start({"mode": mode, "drivers": 2, "rate": 2})
        identity = session["id"]
        deadline = time.monotonic() + 10
        requests = []
        while time.monotonic() < deadline:
            requests = sessions.requests(identity, status="committed")["items"]
            if requests:
                break
            time.sleep(0.05)
        assert requests
        assert sessions.get(identity)["stats"]["drivers"] == 2
        if mode == "durable":
            original = requests[0]
            sessions.action(identity, "restart")
            retained = sessions.requests(identity, search=original["request_id"])["items"]
            assert retained[0]["assignment_id"] == original["assignment_id"]
        else:
            with pytest.raises(ValueError, match="Ephemeral"):
                sessions.action(identity, "restart")
        assert sessions.frames(identity)["frame"]["stats"]["committed"] >= 1
    finally:
        sessions.close()


def test_managed_cluster_recovery_retains_assignment(tmp_path):
    pytest.importorskip("websockets")
    sessions = Sessions(tmp_path)
    try:
        session = sessions.start({"mode": "cluster", "drivers": 4, "rate": 2, "shards": 2})
        identity = session["id"]
        deadline = time.monotonic() + 15
        request = None
        while time.monotonic() < deadline:
            rows = sessions.requests(identity, status="committed")["items"]
            if rows:
                request = rows[0]
                break
            time.sleep(0.05)
        assert request is not None
        shard = request["shard_id"]
        assignment = request["assignment_id"]
        epoch = next(
            s["authority_epoch"] for s in sessions.get(identity)["shards"] if s["shard_id"] == shard
        )
        restarted = sessions.action(identity, "restart", {"shard_id": shard})
        assert (
            next(s["authority_epoch"] for s in restarted["shards"] if s["shard_id"] == shard)
            > epoch
        )
        retained = sessions.requests(identity, search=request["request_id"])["items"]
        assert retained[0]["assignment_id"] == assignment
        events = sessions.events(identity, limit=200)["items"]
        assert any(
            e.get("type") == "RecoveryObserved" and e["event"]["data"]["assignments_preserved"]
            for e in events
        )
        moved = sessions.action(identity, "handoff", {"shard_id": shard, "to_node": "new-node"})
        assert next(s["node"] for s in moved["shards"] if s["shard_id"] == shard) == "new-node"
        stopped = sessions.action(identity, "stop")
        assert stopped["status"] == "stopped"
        assert stopped["capabilities"]["exact_replay"] is False
        assert (
            sessions.requests(identity, search=request["request_id"])["items"][0]["assignment_id"]
            == assignment
        )
        assert sessions.diagnostics(identity)["events"]
    finally:
        sessions.close()
    restored = Sessions(tmp_path)
    try:
        assert restored.get(identity)["status"] == "stopped"
        assert restored.requests(identity, search=request["request_id"])["items"]
        assert restored.frames(identity)["stale"] is True
    finally:
        restored.close()


def test_host_invalid_launch_fails_before_listener():
    from hexfare.server.host import run

    with pytest.raises(ValueError, match="demo fleet"):
        asyncio.run(run(demo_drivers=-1))


def test_live_event_keys_do_not_collide_across_shards_and_coordinator(tmp_path):
    sessions = Sessions(tmp_path)
    try:
        identity = "retained-example"
        sessions._sessions[identity] = {
            "descriptor": {"id": identity},
            "inactive": True,
            "history": deque(
                [
                    {"index": 1, "sequence": 1, "ordering": "coordinator observation order"},
                    {"index": 1, "sequence": 1, "shard_id": "s0", "authority_epoch": 2},
                    {"index": 1, "sequence": 1, "shard_id": "s1", "authority_epoch": 2},
                ]
            ),
        }
        items = sessions.events(identity)["items"]
        assert len({item["index"] for item in items}) == 3
        assert [item["sequence"] for item in items] == [1, 1, 1]
        assert sessions.events(identity)["items"] == items
    finally:
        sessions._sessions.clear()
        sessions.close()


def test_durable_restart_retains_original_request_events_and_authority_keys(tmp_path):
    sessions = Sessions(tmp_path)
    try:
        identity = sessions.start({"mode": "durable", "drivers": 2, "rate": 2})["id"]
        deadline = time.monotonic() + 10
        request = None
        while time.monotonic() < deadline:
            rows = sessions.requests(identity, status="committed")["items"]
            if rows:
                request = rows[0]
                break
            time.sleep(0.02)
        assert request is not None
        original = sessions.events(identity, request_id=request["request_id"], limit=200)["items"]
        original_keys = {
            row["index"] for row in original if row["event"]["type"] in {"Ride", "Accept"}
        }
        assert len(original_keys) == 2
        sessions.action(identity, "restart")
        retained = sessions.events(identity, request_id=request["request_id"], limit=200)["items"]
        assert original_keys <= {row["index"] for row in retained}
        assert len({row["index"] for row in retained}) == len(retained)
        sessions.action(identity, "stop")
    finally:
        sessions.close()
    restored = Sessions(tmp_path)
    try:
        retained = restored.events(identity, request_id=request["request_id"], limit=200)["items"]
        assert original_keys <= {row["index"] for row in retained}
    finally:
        restored.close()


def test_concurrent_restart_then_stop_reaps_replacement_authority(tmp_path):
    sessions = Sessions(tmp_path)
    try:
        identity = sessions.start({"mode": "durable", "drivers": 2, "rate": 2})["id"]

        async def exercise():
            old_server = sessions._sessions[identity]["server"]
            results = await asyncio.gather(
                sessions._action(identity, "restart", {}),
                sessions._action(identity, "stop", {}),
                return_exceptions=True,
            )
            assert all(isinstance(result, dict) for result in results), results
            assert results[-1]["status"] == "stopped"
            retained = sessions._sessions[identity]
            assert retained["inactive"]
            assert not old_server.is_serving()
            assert not any(key in retained for key in ("server", "host", "ledger", "client_tasks"))

        sessions._call(exercise())
        assert sessions.get(identity)["status"] == "stopped"
    finally:
        sessions.close()


def test_stopped_diagnostics_keep_retained_events_beyond_http_page_limit(tmp_path):
    sessions = Sessions(tmp_path)
    try:
        identity = sessions.start({"mode": "ephemeral", "drivers": 1, "rate": 0.1})["id"]

        async def append_history():
            host = sessions._sessions[identity]["host"]
            await host.submit(Register("retention-driver", 40.75, -73.98))
            driver = host.actor.drivers["retention-driver"]
            for sequence in range(350):
                await host.submit(Ping(driver.driver_id, driver.session, sequence, 40.75, -73.98))

        sessions._call(append_history())
        tail = sessions.events(identity, offset=200, limit=200)
        assert tail["total"] > 350
        last = tail["items"][-1]["index"]
        sessions.action(identity, "stop")
        retained = sessions.events(identity, offset=200, limit=200)
        assert retained["total"] > 350
        assert last in {row["index"] for row in retained["items"]}
        exported = sessions.diagnostics(identity)
        assert last in {row["index"] for row in exported["events"]}
    finally:
        sessions.close()
    restored = Sessions(tmp_path)
    try:
        assert last in {row["index"] for row in restored.diagnostics(identity)["events"]}
    finally:
        restored.close()


def test_recovery_inventory_checks_active_identity_after_completed_history(tmp_path):
    ledger = Ledger(tmp_path / "recovery-inventory.sqlite3")
    try:
        actor = DurableShard(ledger, "s0")
        actor.step(Register("d", 40.75, -73.98), 0)
        for index in range(101):
            actor.step(Ride(f"r{index}", "rider", 40.75, -73.98), index * 3 + 1)
            actor.step(Accept("d", 1, actor.drivers["d"].hold_id), index * 3 + 2)
            if index < 100:
                actor.step(Complete("d", 1, actor.drivers["d"].assignment_id), index * 3 + 3)
        late_active = actor.drivers["d"].assignment_id

        class Peer:
            async def call(self, kind, **query):
                assert kind == "inspect"
                return {"inspection": _inspection(actor, ledger, "s0", actor.now_us, query)}

        active = asyncio.run(Sessions._assignment_inventory(Peer(), status="active"))
        after = asyncio.run(Sessions._assignment_inventory(Peer()))
        assert set(active) == {late_active}
        assert active[late_active]["request_id"] == "r100"
        assert len(after) == 101
        assert set(active) <= set(after)
    finally:
        ledger.close()
