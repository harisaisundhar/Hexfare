"""Actual socket and process path for a cross-shard ride."""

import asyncio
import json
import os
import signal

import pytest

from hexfare.cluster.gateway import Gateway
from hexfare.cluster.ledger import Ledger
from hexfare.cluster.ownership import ShardMap
from hexfare.cluster.worker import Worker
from hexfare.core.events import Accept, Register, Ride, encode_event
from hexfare.load import Client


def _identity_on(shard_map, shard, kind):
    return next(
        f"{kind}-{index}"
        for index in range(1000)
        if shard_map.owner(kind, f"{kind}-{index}") == shard
    )


def test_cross_shard_ride_retries_after_gateway_restart(tmp_path):
    pytest.importorskip("websockets")
    from websockets.asyncio.server import serve

    async def exercise():
        path = tmp_path / "cluster.sqlite3"
        gateway = Gateway(path, ("s0", "s1"))
        await gateway.start()
        try:
            async with serve(gateway.handler, "127.0.0.1", 0, compression=None) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                driver_id = _identity_on(gateway.map, "s1", "driver")
                request_id = _identity_on(gateway.map, "s0", "request")
                driver = await Client.connect(url, driver_id, driver=True)
                rider = await Client.connect(url, "rider")
                try:
                    await driver.send(Register(driver_id, 40.75, -73.98))
                    await asyncio.wait_for(driver.registered.wait(), 5)
                    await rider.send(Ride(request_id, "rider", 40.75, -73.98))
                    async with asyncio.timeout(5):
                        while request_id not in rider.results:
                            await asyncio.sleep(0.01)
                    assert rider.results[request_id][1]["status"] == "committed"
                    assignment_id = rider.results[request_id][1]["assignment_id"]
                    assert gateway.ledger.executor(request_id) == "s1"
                finally:
                    await driver.close()
                    await rider.close()
        finally:
            await gateway.close()

        restarted = Gateway(path, ("s0", "s1"))
        await restarted.start()
        try:
            async with serve(restarted.handler, "127.0.0.1", 0, compression=None) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                rider = await Client.connect(url, "rider")
                try:
                    await rider.send(Ride(request_id, "rider", 40.75, -73.98))
                    async with asyncio.timeout(5):
                        while request_id not in rider.results:
                            await asyncio.sleep(0.01)
                    assert rider.results[request_id][1]["status"] == "committed"
                    assert rider.results[request_id][1]["assignment_id"] == assignment_id
                    assert restarted.ledger.executor(request_id) == "s1"
                finally:
                    await rider.close()
        finally:
            await restarted.close()

    asyncio.run(exercise())


def test_cluster_rejects_unmigrated_membership_change(tmp_path):
    path = tmp_path / "cluster.sqlite3"
    gateway = Gateway(path, ("s0", "s1"))
    gateway.ledger.close()
    with pytest.raises(ValueError, match="membership changed"):
        Gateway(path, ("s0", "s1", "s2"))


def test_gateway_lock_and_worker_recovery(tmp_path):
    async def exercise():
        path = tmp_path / "cluster.sqlite3"
        gateway = Gateway(path, ("s0", "s1"))
        await gateway.start()
        rival = Gateway(path, ("s0", "s1"))
        try:
            with pytest.raises(RuntimeError, match="another gateway"):
                await rival.start()
            old = gateway.workers["s0"]
            old.process.kill()
            async with asyncio.timeout(10):
                while gateway.workers["s0"] is old or gateway.workers["s0"].epoch is None:
                    await asyncio.sleep(0.05)
            assert gateway.workers["s0"].epoch > old.epoch
            recovered = gateway.workers["s0"]
            version = gateway.ledger.handoff(
                "s0", expected_epoch=recovered.epoch, from_node="s0", to_node="replacement"
            )
            async with asyncio.timeout(10):
                while gateway.workers["s0"] is recovered or gateway.workers["s0"].epoch is None:
                    await asyncio.sleep(0.05)
            assert gateway.workers["s0"].node == "replacement"
            assert gateway.workers["s0"].placement_version == version
        finally:
            await gateway.close()
        replacement = Gateway(path, ("s0", "s1"))
        await replacement.start()
        await replacement.close()

    asyncio.run(exercise())


def test_decline_retries_globally_and_committed_effect_is_redelivered(tmp_path):
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve

    async def exercise():
        gateway = Gateway(tmp_path / "cluster.sqlite3", ("s0", "s1"))
        await gateway.start()
        try:
            async with serve(gateway.handler, "127.0.0.1", 0) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                first_id = _identity_on(gateway.map, "s0", "driver")
                second_id = _identity_on(gateway.map, "s1", "driver")
                second = await Client.connect(url, second_id, driver=True, trip_s=60)
                await second.send(Register(second_id, 40.7501, -73.98))
                await asyncio.wait_for(second.registered.wait(), 5)
                async with connect(url, proxy=None) as first, connect(url, proxy=None) as rider:
                    first_hello = json.loads(await first.recv())
                    rider_hello = json.loads(await rider.recv())

                    async def send(socket, hello, event):
                        await socket.send(
                            json.dumps(
                                {
                                    "schema_version": 1,
                                    "run_id": hello["run_id"],
                                    **encode_event(event),
                                }
                            )
                        )

                    await send(first, first_hello, Register(first_id, 40.75, -73.98))
                    registered = json.loads(await asyncio.wait_for(first.recv(), 5))
                    await send(rider, rider_hello, Ride("global-retry", "r", 40.75, -73.98))
                    offer = json.loads(await asyncio.wait_for(first.recv(), 5))
                    assert offer["type"] == "Offer"
                    await send(
                        first,
                        first_hello,
                        Accept(
                            first_id, registered["data"]["session"], offer["data"]["hold_id"], False
                        ),
                    )
                    async with asyncio.timeout(5):
                        while True:
                            result = json.loads(await rider.recv())
                            if (
                                result["type"] == "Result"
                                and result["data"]["status"] == "committed"
                            ):
                                break
                    assert gateway.ledger.executor("global-retry") == "s1"
                    effect_id = result["effect_id"]
                    assignment_id = result["data"]["assignment_id"]
                # No AckEffect was sent by the raw rider. Its original committed
                # effect must survive a worker crash and be replayed unchanged.
                old = gateway.workers["s1"]
                old.process.kill()
                async with asyncio.timeout(10):
                    while gateway.workers["s1"] is old or gateway.workers["s1"].epoch is None:
                        await asyncio.sleep(0.05)
                async with connect(url, proxy=None) as rider:
                    hello = json.loads(await rider.recv())
                    await send(rider, hello, Ride("global-retry", "r", 40.75, -73.98))
                    async with asyncio.timeout(5):
                        while True:
                            replayed = json.loads(await rider.recv())
                            if replayed.get("effect_id") == effect_id:
                                break
                    assert replayed["data"]["assignment_id"] == assignment_id
                await second.close()
        finally:
            await gateway.close()

    asyncio.run(exercise())


def test_kill_after_accept_before_client_delivery(tmp_path):
    async def exercise():
        path = tmp_path / "cluster.sqlite3"
        suppressed = []
        worker = Worker(path, "s0", lambda _worker, effects: suppressed.extend(effects))
        await worker.start()
        try:
            await worker.command(Register("d", 40.75, -73.98))
            await worker.command(Ride("crash-boundary", "r", 40.75, -73.98))
            offer = next(effect for effect in suppressed if effect["kind"] == "Offer")
            await worker.command(Accept("d", 1, offer["data"]["hold_id"]))
            committed = next(effect for effect in suppressed if effect["kind"] == "Assigned")
            # No client route exists: all effects have been suppressed before delivery.
            worker.process.kill()
        finally:
            await worker.close()
        recovered_effects = []
        recovered = Worker(path, "s0", lambda _worker, effects: recovered_effects.extend(effects))
        await recovered.start()
        try:
            await recovered.command(Register("d", 40.75, -73.98))
            await recovered.call("pending", audience="driver", actor_id="d")
            assigned = next(e for e in recovered_effects if e["kind"] == "Assigned")
            assert assigned["effect_id"] == committed["effect_id"]
            assert assigned["data"] == committed["data"]
            proof = await recovered.call("retired", request_id="crash-boundary")
            assert not proof["retired"]
        finally:
            await recovered.close()

    asyncio.run(exercise())


def test_deadline_expires_across_worker_downtime(tmp_path):
    async def exercise():
        path = tmp_path / "cluster.sqlite3"
        worker = Worker(path, "s0", lambda *_: None)
        await worker.start()
        try:
            await worker.command(Register("d", 40.75, -73.98))
            await worker.command(Ride("deadline", "r", 40.75, -73.98, 100_000))
            worker.process.kill()
        finally:
            await worker.close()
        await asyncio.sleep(0.15)
        effects = []
        recovered = Worker(path, "s0", lambda _, batch: effects.extend(batch))
        await recovered.start()
        try:
            await recovered.call("pending", audience="rider", actor_id="r")
            assert any(e["data"].get("status") == "deadline_exceeded" for e in effects)
        finally:
            await recovered.close()

    asyncio.run(exercise())


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="requires POSIX process suspension")
def test_peer_pause_times_out_and_terminates_worker(tmp_path):
    async def exercise():
        worker = Worker(tmp_path / "cluster.sqlite3", "s0", lambda *_: None)
        await worker.start()
        try:
            os.kill(worker.process.pid, signal.SIGSTOP)
            with pytest.raises(TimeoutError):
                await worker.candidate(40.75, -73.98)
            # SIGTERM is deferred for a suspended process; resume it for cleanup.
            os.kill(worker.process.pid, signal.SIGCONT)
        finally:
            await worker.close()
        assert not worker.process.is_alive()

    asyncio.run(exercise())


def test_first_delivery_after_coordinator_deadline_cannot_offer(tmp_path):
    async def exercise():
        path = tmp_path / "cluster.sqlite3"
        ledger = Ledger(path)
        ride = Ride("expired-before-forward", "r", 40.75, -73.98)
        ledger.route_request(ride, ShardMap(1, ("s0",)))
        ledger.begin_retry(ride)
        ledger.db.execute("UPDATE retry_state SET deadline_ns=0")
        ledger.close()
        effects = []
        worker = Worker(path, "s0", lambda _, batch: effects.extend(batch))
        await worker.start()
        try:
            await worker.command(Register("d", 40.75, -73.98))
            await worker.command(ride)
            assert not any(e["kind"] == "Offer" for e in effects)
            assert any(e["data"].get("status") == "deadline_exceeded" for e in effects)
        finally:
            await worker.close()

    asyncio.run(exercise())
