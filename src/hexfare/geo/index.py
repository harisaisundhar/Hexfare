"""H3 buckets with a conservative spherical-cap cover, not a guessed k-ring.

If p is within R of q, its cell center is within R + max_cell_radius of q.
We filter the occupied cells by that bound, then filter points by exact distance.
This trades some cell scanning for a simple completeness argument independent
of grid-ring geometry, latitude, and pentagon distortion.
"""

from math import asin, cos, isfinite, radians, sin, sqrt

from h3.api import basic_int as h3

EARTH_M = 6_371_008.8


def validate_position(lat: float, lon: float) -> None:
    if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("coordinates must be finite latitude/longitude in range")


def distance_m(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    p, q = radians(a_lat), radians(b_lat)
    dlat, dlon = q - p, radians(b_lon - a_lon)
    z = sin(dlat / 2) ** 2 + cos(p) * cos(q) * sin(dlon / 2) ** 2
    return 2 * EARTH_M * asin(sqrt(min(1.0, max(0.0, z))))


class SpatialIndex:
    def __init__(self, resolution: int = 9):
        self.resolution = resolution
        self.cells: dict[int, set[str]] = {}
        self.positions: dict[str, tuple[float, float, int]] = {}
        self.geometry: dict[int, tuple[float, float, float]] = {}

    def update(self, identity: str, lat: float, lon: float) -> None:
        validate_position(lat, lon)
        cell = h3.latlng_to_cell(lat, lon, self.resolution)
        old = self.positions.get(identity)
        if old is None or old[2] != cell:
            self.remove(identity)
            self.cells.setdefault(cell, set()).add(identity)
            if cell not in self.geometry:
                c_lat, c_lon = h3.cell_to_latlng(cell)
                # Triangle inequality via the center: include numerical margin.
                radius = max(distance_m(c_lat, c_lon, *v) for v in h3.cell_to_boundary(cell))
                self.geometry[cell] = (c_lat, c_lon, radius * 1.01 + 1)
        self.positions[identity] = (lat, lon, cell)

    def remove(self, identity: str) -> None:
        old = self.positions.pop(identity, None)
        if old is not None:
            bucket = self.cells[old[2]]
            bucket.remove(identity)
            if not bucket:
                del self.cells[old[2]]
                self.geometry.pop(old[2], None)

    def query(self, lat: float, lon: float, radius_m: float) -> list[tuple[int, str]]:
        result = []
        for cell in sorted(self.cells):
            c_lat, c_lon, bound = self.geometry[cell]
            if distance_m(lat, lon, c_lat, c_lon) > radius_m + bound:
                continue
            for identity in sorted(self.cells[cell]):
                p_lat, p_lon, _ = self.positions[identity]
                d = distance_m(lat, lon, p_lat, p_lon)
                if d <= radius_m:
                    result.append((round(d * 1000), identity))
        return sorted(result)

    def nearest(self, lat, lon, radius_m, *, eligible, bucket_mm=1):
        """Exact nearest eligible point under round(distance_mm / bucket_mm).

        Visit occupied cells by spherical lower bound. Stop only when even a rounding
        tie is impossible. This preserves the dispatch cost/identity tie break without
        computing and sorting every point in a dense query radius.
        """
        if not isfinite(bucket_mm) or bucket_mm <= 0:
            raise ValueError("distance bucket must be positive and finite")
        cells = sorted(
            (max(0, distance_m(lat, lon, c_lat, c_lon) - bound), cell)
            for cell, (c_lat, c_lon, bound) in self.geometry.items()
        )
        best = None
        best_distance = radius_m
        for lower, cell in cells:
            if lower > radius_m or lower > best_distance + (bucket_mm + 1) / 1000:
                break
            for identity in self.cells[cell]:
                if not eligible(identity):
                    continue
                p_lat, p_lon, _ = self.positions[identity]
                distance = distance_m(lat, lon, p_lat, p_lon)
                if distance > radius_m:
                    continue
                mm = round(distance * 1000)
                candidate = (round(mm / bucket_mm), identity, mm)
                if best is None or candidate < best:
                    best, best_distance = candidate, distance
        return (best[2], best[1]) if best is not None else None
