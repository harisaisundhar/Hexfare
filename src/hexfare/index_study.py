"""Local spatial index comparison with identical points and an exact-distance oracle."""

import math
import time

from hexfare.geo.index import EARTH_M, SpatialIndex, distance_m
from hexfare.provenance import provenance
from hexfare.sim.metrics import quantiles
from hexfare.sim.world import keyed
from hexfare.storage import write_json


class GeohashBuckets:
    """Fixed precision geohash bit grid; enumerate intersecting geographic cells."""

    def __init__(self):
        self.points = {}
        self.buckets = {}

    @staticmethod
    def cell(lat, lon):
        # Six geohash characters: 15 longitude and 15 latitude bits.
        return int((lat + 90) / 180 * 32768), int((lon + 180) / 360 * 32768)

    def update(self, identity, lat, lon):
        if identity in self.points:
            old = self.points[identity]
            self.buckets[self.cell(*old)].remove(identity)
        self.points[identity] = lat, lon
        self.buckets.setdefault(self.cell(lat, lon), set()).add(identity)

    def query(self, lat, lon, radius):
        dy = math.degrees(radius / EARTH_M)
        dx = math.degrees(math.asin(math.sin(radius / EARTH_M) / math.cos(math.radians(lat))))
        lo, hi = self.cell(lat - dy, lon - dx), self.cell(lat + dy, lon + dx)
        candidates = {
            i
            for y in range(lo[0], hi[0] + 1)
            for x in range(lo[1], hi[1] + 1)
            for i in self.buckets.get((y, x), ())
        }
        return sorted(
            (round(distance_m(lat, lon, *self.points[i]) * 1000), i)
            for i in candidates
            if distance_m(lat, lon, *self.points[i]) <= radius
        )


class RTree:
    def __init__(self):
        from rtree.index import Index

        self.tree, self.points = Index(), {}

    def update(self, identity, lat, lon):
        if identity in self.points:
            y, x = self.points[identity]
            self.tree.delete(int(identity), (x, y, x, y))
        self.points[identity] = lat, lon
        self.tree.insert(int(identity), (lon, lat, lon, lat))

    def query(self, lat, lon, radius):
        dy = math.degrees(radius / EARTH_M)
        dx = math.degrees(math.asin(math.sin(radius / EARTH_M) / math.cos(math.radians(lat))))
        return sorted(
            (round(distance_m(lat, lon, *self.points[str(i)]) * 1000), str(i))
            for i in self.tree.intersection((lon - dx, lat - dy, lon + dx, lat + dy))
            if distance_m(lat, lon, *self.points[str(i)]) <= radius
        )


def index_study(output, *, points=10000, queries=100):
    if not 1 <= points <= 20000 or not 1 <= queries <= 1000:
        raise ValueError("index study budget exceeded")
    positions = [
        (40.755 + (keyed(0, i, "lat") - 0.5) * 0.1, -73.985 + (keyed(0, i, "lon") - 0.5) * 0.1)
        for i in range(points)
    ]
    report = {
        "environment": provenance(),
        "points": points,
        "queries_per_radius": queries,
        "scope": "NYC local coordinates, warm in-process indexes, exact spherical filtering",
        "results": [],
    }
    for name, factory in (("h3", SpatialIndex), ("geohash", GeohashBuckets), ("rtree", RTree)):
        index = factory()
        updates = []
        for i, position in enumerate(positions):
            start = time.perf_counter_ns()
            index.update(str(i), *position)
            updates.append((time.perf_counter_ns() - start) / 1000)
        for radius in (1000, 2000, 3000):
            times, recall, precision = [], [], []
            for q in range(queries):
                lat, lon = positions[q % points]
                expected = {
                    str(i) for i, p in enumerate(positions) if distance_m(lat, lon, *p) <= radius
                }
                start = time.perf_counter_ns()
                actual = {i for _, i in index.query(lat, lon, radius)}
                times.append((time.perf_counter_ns() - start) / 1000)
                recall.append(len(actual & expected) / len(expected))
                precision.append(len(actual & expected) / len(actual) if actual else 1)
            report["results"].append(
                {
                    "index": name,
                    "radius_m": radius,
                    "update_us": quantiles(updates),
                    "query_us": quantiles(times),
                    "minimum_recall": min(recall),
                    "minimum_precision": min(precision),
                }
            )
    write_json(output, report)
    return report
