import pytest

from hexfare.benchmark import aggregate, capacity_bracket, histogram_percentiles
from hexfare.geo.index import SpatialIndex, distance_m
from hexfare.index_study import GeohashBuckets, RTree
from hexfare.routing.graph import import_osm


def test_process_aggregate_keeps_missing_operations_in_denominator():
    row = {
        "generator_valid": False,
        "matching_gate_passed": False,
        "operations": [
            {"status": "successful", "intended_ns": 0, "terminal_ns": 1000},
            {"status": "unsent", "intended_ns": 2000},
        ],
    }
    result = aggregate([row])
    assert result["commit_fraction"] == 0.5
    assert not result["generator_valid"]


def test_alternative_indexes_update_and_exact_boundary():
    pytest.importorskip("rtree")
    for factory in (GeohashBuckets, RTree):
        index = factory()
        index.update("0", 40.75, -73.98)
        index.update("1", 40.76, -73.98)
        radius = distance_m(40.75, -73.98, 40.76, -73.98)
        assert {i for _, i in index.query(40.75, -73.98, radius + 0.001)} == {"0", "1"}
        index.update("1", 41, -74)
        assert {i for _, i in index.query(40.75, -73.98, radius)} == {"0"}


def test_complete_ways_preserve_supplied_geometry_outside_crop(tmp_path):
    from pathlib import Path

    raw = (
        Path("examples/roads.osm")
        .read_text()
        .replace(
            '<node id="1"',
            '<bounds minlon="-73.991" minlat="40.749" '
            'maxlon="-73.9895" maxlat="40.752"/><node id="1"',
            1,
        )
    )
    path = tmp_path / "roads.osm"
    path.write_text(raw)
    clipped = import_osm(path)
    complete = import_osm(path, retain_complete_ways=True)
    assert len(complete["edges"]) > len(clipped["edges"])
    assert complete["source"]["requested_bbox"][2] == -73.9895
    assert complete["source"]["bbox"][2] > -73.9895


def test_nearest_matches_full_cost_order_with_updates_and_eligibility():
    import random

    rng = random.Random(17)
    index = SpatialIndex()
    for i in range(600):
        index.update(str(i), 40.75 + rng.uniform(-0.05, 0.05), -73.98 + rng.uniform(-0.05, 0.05))
    for bucket in (0.1, 1, 8, 1000):
        for radius in (0, 50, 1000, 3000):
            lat, lon = 40.75 + rng.uniform(-0.02, 0.02), -73.98 + rng.uniform(-0.02, 0.02)

            def eligible(identity):
                return int(identity) % 3 != 0

            expected = min(
                (
                    (round(mm / bucket), identity, mm)
                    for mm, identity in index.query(lat, lon, radius)
                    if eligible(identity)
                ),
                default=None,
            )
            actual = index.nearest(lat, lon, radius, eligible=eligible, bucket_mm=bucket)
            assert actual == ((expected[2], expected[1]) if expected else None)
    index.update("0", 40.75, -73.98)
    index.update("1", 40.75, -73.98)
    assert index.nearest(40.75, -73.98, 0, eligible=lambda _: True) == (0, "0")
    index.remove("0")
    assert index.nearest(40.75, -73.98, 0, eligible=lambda _: True) == (0, "1")


def test_bracket_needs_valid_observations_on_both_sides():
    def row(rate, passed, valid=True):
        return {"rate": rate, "matching_gate_passed": passed, "generator_valid": valid}

    assert capacity_bracket([row(25, False)]) is None
    assert capacity_bracket([row(5, True), row(10, False, False)]) is None
    assert capacity_bracket([row(5, True), row(10, False)]) == {
        "passing_rate": 5,
        "failing_rate": 10,
    }
    assert capacity_bracket([row(5, False), row(10, True)]) is None
    assert histogram_percentiles([{"1": 99}, {"100": 1}])["p99"] == 100


def test_cached_wire_schema_preserves_strict_validation():
    import json

    from hexfare.server.codec import _schema, decode_client

    message = {
        "schema_version": 1,
        "run_id": "run",
        "type": "Ping",
        "data": {"driver_id": "d", "session": 1, "seq": 0, "lat": 40.75, "lon": -73.98},
    }
    for _ in range(3):
        assert decode_client(json.dumps(message), "run").seq == 0
    assert _schema.cache_info().hits >= 2
    message["data"]["seq"] = True
    with pytest.raises(ValueError, match="invalid type"):
        decode_client(json.dumps(message), "run")
    message["data"]["seq"] = 1
    message["data"]["extra"] = 1
    with pytest.raises(ValueError, match="unknown fields"):
        decode_client(json.dumps(message), "run")


def test_live_single_authority_registration_ping_and_commit():
    import asyncio
    import json
    import time

    pytest.importorskip("websockets")
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve

    from hexfare.core.events import Register, Ride
    from hexfare.load import Client
    from hexfare.server.host import Host

    async def exercise():
        host = Host()
        host.spawn(host.consume())
        host.spawn(host.feed())
        try:
            async with serve(host.handler, "127.0.0.1", 0, compression=None) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                driver = await Client.connect(url, "d", driver=True)
                rider = await Client.connect(url, "r")
                try:
                    await driver.send(Register("d", 40.755, -73.985))
                    await asyncio.wait_for(driver.registered.wait(), 2)
                    await driver.pings(40.755, -73.985, time.perf_counter_ns() + 1_000_000)
                    await rider.send(Ride("ride", "r", 40.755, -73.985))
                    async with asyncio.timeout(3):
                        while not rider.results or not driver.ping_rtt_us:
                            await asyncio.sleep(0.01)
                    assert rider.results["ride"][1]["status"] == "committed"
                    assert (
                        rider.server_environment["execution_hash"]
                        == host.environment["execution_hash"]
                    )
                    assert host.gps_ingest.count == 1
                    assert host.ride_to_offer.count == 1
                    async with connect(url, compression=None, proxy=None) as observer:
                        hello = json.loads(await observer.recv())
                        await observer.send(
                            json.dumps({"type": "Subscribe", "run_id": hello["run_id"]})
                        )
                        snapshot = json.loads(await asyncio.wait_for(observer.recv(), 2))
                        assert snapshot["type"] == "Snapshot"
                        assert snapshot["run_id"] == rider.run_id
                        assert snapshot["data"]["drivers"][0]["driver_id"] == "d"
                finally:
                    await driver.close()
                    await rider.close()
        finally:
            await host.close()

    asyncio.run(exercise())


def test_managed_freeze_is_scoped_and_receipted(tmp_path):
    import gc
    import socket

    pytest.importorskip("websockets")
    from hexfare.benchmark import multiprocess

    sockets = [socket.socket(), socket.socket()]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        port, http_port = [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()
    frozen_before = gc.get_freeze_count()
    report = multiprocess(
        tmp_path / "bench",
        url=f"ws://127.0.0.1:{port}",
        http_port=http_port,
        manage_server=True,
        freeze_warmup=True,
        drivers=4,
        workers=2,
        rates=(2,),
        seconds=1,
        warmup_seconds=1,
    )
    assert gc.get_freeze_count() == frozen_before
    assert report["status"] == "complete"
    assert report["runs"][0]["freeze_receipt"]["frozen_objects"] > 0
    assert report["runs"][0]["server_environment"]["transport_ping_interval"] is None
    assert report["runs"][0]["driver_send_to_ack_us"]["count"] == 4


def test_send_keeps_deadline_for_paused_transport_below_high_water(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from hexfare.core.events import Ping
    from hexfare.load import Client

    class Socket:
        state = SimpleNamespace(name="OPEN")
        paused = False
        transport = SimpleNamespace(
            get_write_buffer_limits=lambda: (8192, 32768),
            get_write_buffer_size=lambda: 16000,
            is_closing=lambda: False,
        )

        async def send(self, payload):
            if self.paused:
                await asyncio.sleep(10)

    timeout = asyncio.timeout
    deadlines = []

    def short_timeout(seconds):
        deadlines.append(seconds)
        return timeout(0.01)

    monkeypatch.setattr(asyncio, "timeout", short_timeout)

    async def exercise():
        client = Client.__new__(Client)
        client.socket, client.run_id = Socket(), "test"
        event = Ping("d", 1, 0, 40.75, -73.98)
        await client.send(event)
        assert not deadlines
        client.socket.paused = True
        with pytest.raises(TimeoutError):
            await client.send(event)
        assert deadlines == [2]

    asyncio.run(exercise())
