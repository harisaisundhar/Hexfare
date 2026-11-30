"""Bounded sequential end-to-end diagnostic; never a capacity benchmark."""

import argparse
import asyncio
import cProfile
import platform
import pstats
import tempfile
import time
from pathlib import Path

from websockets.asyncio.server import serve

from hexfare.cluster.gateway import Gateway
from hexfare.core.events import Register, Ride
from hexfare.load import Client, percentiles
from hexfare.storage import write_json


async def arm(directory, shards, drivers=40, rides=30):
    authority = Gateway(
        Path(directory) / f"{shards}.sqlite3", tuple(f"s{i}" for i in range(shards))
    )
    await authority.start()
    fleet = []
    samples = []
    try:
        async with serve(authority.handler, "127.0.0.1", 0, compression=None) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            for i in range(drivers):
                client = await Client.connect(url, f"d{i}", driver=True, trip_s=60, pickup=False)
                fleet.append(client)
                await client.send(Register(f"d{i}", 40.75, -73.98))
                await asyncio.wait_for(client.registered.wait(), 5)
            rider = await Client.connect(url, "r")
            try:
                for i in range(rides):
                    identity = f"ride-{i}"
                    started = time.perf_counter_ns()
                    await rider.send(Ride(identity, "r", 40.75, -73.98))
                    async with asyncio.timeout(10):
                        while identity not in rider.results:
                            await asyncio.sleep(0.0005)
                    samples.append((time.perf_counter_ns() - started) / 1000)
                    assert rider.results[identity][1]["status"] == "committed"
            finally:
                await rider.close()
            return {
                "shards": shards,
                "drivers": drivers,
                "requests": rides,
                "committed": rides,
                "latency_us": percentiles(samples),
                "samples_us": samples,
            }
    finally:
        await asyncio.gather(*(client.close() for client in fleet))
        await authority.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    profiler = cProfile.Profile()
    with tempfile.TemporaryDirectory(prefix="hexfare-profile-") as directory:
        profiler.enable()
        arms = [asyncio.run(arm(directory, shards)) for shards in (1, 2)]
        profiler.disable()
    stats = pstats.Stats(profiler)
    top = sorted(stats.stats.items(), key=lambda item: item[1][3], reverse=True)[:20]
    write_json(
        args.out,
        {
            "kind": "sequential-cluster-diagnostic",
            "python": platform.python_version(),
            "scope": "40 drivers, 30 sequential requests per arm; gateway cProfile only",
            "limitations": [
                "not an open-loop capacity or SLO measurement",
                "no worker CPU profile; timings include client polling",
                "one run per arm; shared machine noise is uncontrolled",
            ],
            "arms": arms,
            "gateway_profile": [
                {
                    "file": Path(key[0]).name,
                    "line": key[1],
                    "function": key[2],
                    "calls": value[1],
                    "self_seconds": value[2],
                    "cumulative_seconds": value[3],
                }
                for key, value in top
            ],
        },
    )


if __name__ == "__main__":
    main()
