"""Actual socket and process path for a cross-shard ride."""

import asyncio

import pytest

from hexfare.cluster.gateway import Gateway
from hexfare.core.events import Register, Ride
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
        finally:
            await gateway.close()
        replacement = Gateway(path, ("s0", "s1"))
        await replacement.start()
        await replacement.close()

    asyncio.run(exercise())
