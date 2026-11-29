"""Paired dense-fleet selection microbenchmark; never a socket-capacity claim.

Run with the installed project: python scripts/profile_dispatch.py --out artifacts/micro.json
"""

import argparse
import time

from hexfare.geo.index import SpatialIndex
from hexfare.provenance import provenance
from hexfare.sim.metrics import quantiles
from hexfare.sim.world import keyed
from hexfare.storage import write_json


def profile(drivers=10000, queries=100):
    if not 2 <= drivers <= 20000 or not 1 <= queries <= 500:
        raise ValueError("invalid microbenchmark budget")
    index = SpatialIndex()
    for i in range(drivers):
        index.update(
            str(i),
            40.755 + (keyed(42, i, "lat") - 0.5) * 0.02,
            -73.985 + (keyed(42, i, "lon") - 0.5) * 0.012,
        )
    excluded = {str(i) for i in range(drivers) if i % 7 == 0}

    def eligible(identity):
        return identity not in excluded

    def full(lat, lon):
        return min(
            (
                (round(mm / 8), identity)
                for mm, identity in index.query(lat, lon, 2000)
                if eligible(identity)
            ),
            default=None,
        )

    def bounded(lat, lon):
        nearest = index.nearest(lat, lon, 2000, eligible=eligible, bucket_mm=8)
        return (round(nearest[0] / 8), nearest[1]) if nearest else None

    points = [
        (40.755 + (keyed(3, i, "lat") - 0.5) * 0.005, -73.985 + (keyed(3, i, "lon") - 0.5) * 0.005)
        for i in range(queries)
    ]
    expected = [full(*point) for point in points]
    samples = {"full_radius": [], "bounded_nearest": []}
    for name, implementation in (
        ("full_radius", full),
        ("bounded_nearest", bounded),
        ("bounded_nearest", bounded),
        ("full_radius", full),
    ):
        for point, oracle in zip(points, expected, strict=True):
            start = time.perf_counter_ns()
            answer = implementation(*point)
            samples[name].append((time.perf_counter_ns() - start) / 1000)
            if answer != oracle:
                raise AssertionError("bounded query changed rounded-cost/identity selection")
    return {
        "environment": provenance(),
        "drivers": drivers,
        "queries": queries,
        "verification": "all selections equal the full-radius oracle",
        "selection_us": {name: quantiles(values) for name, values in samples.items()},
        "limitations": [
            "Alternating two repetitions per implementation on one host.",
            "Static dense fleet, fixed 2km radius and 8m/s quantized cost.",
            "No network, heartbeat, road-routing or production-capacity inference.",
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drivers", type=int, default=10000)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    write_json(args.out, profile(args.drivers, args.queries))
