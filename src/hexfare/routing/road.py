"""Deterministic directed routing with partial-edge snaps and turn-state Dijkstra."""

import hashlib
import heapq
import json
import math
from bisect import bisect_right
from collections import Counter, OrderedDict, defaultdict
from dataclasses import asdict, dataclass

from hexfare.geo.index import distance_m, validate_position
from hexfare.routing.graph import validate_graph
from hexfare.sim.trace import canonical


@dataclass(frozen=True, slots=True)
class Profile:
    slowdown: float = 1
    max_snap_m: float = 80
    connector_speed_mps: float = 3
    signal_delay_us: int = 10_000_000
    turn_delay_us: int = 2_000_000
    uturn_delay_us: int = 20_000_000
    max_settled: int = 50_000

    def __post_init__(self):
        if (
            not 1 <= self.slowdown <= 10
            or not 0 < self.max_snap_m <= 250
            or not 0 < self.connector_speed_mps <= 10
        ):
            raise ValueError("invalid road slowdown/snap/connector profile")
        for value in (self.signal_delay_us, self.turn_delay_us, self.uturn_delay_us):
            if type(value) is not int or not 0 <= value <= 120_000_000:
                raise ValueError("road delays must be bounded integer microseconds")
        if type(self.max_settled) is not int or not 1 <= self.max_settled <= 200_000:
            raise ValueError("invalid road search budget")


@dataclass(frozen=True, slots=True)
class Route:
    points: tuple[tuple[float, float], ...]
    segment_us: tuple[int, ...]
    access_us: int = 0

    @property
    def duration_us(self):
        return sum(self.segment_us)

    @property
    def length_m(self):
        return sum(distance_m(*a, *b) for a, b in zip(self.points, self.points[1:], strict=False))

    def position(self, fraction):
        if not self.segment_us:
            return self.points[-1]
        cumulative, total = [0], 0
        for duration in self.segment_us:
            total += duration
            cumulative.append(total)
        target = min(1, max(0, fraction)) * total
        index = min(len(self.segment_us) - 1, bisect_right(cumulative, target) - 1)
        weight = (target - cumulative[index]) / self.segment_us[index]
        return tuple(
            a + (b - a) * weight
            for a, b in zip(self.points[index], self.points[index + 1], strict=True)
        )

    def geometry(self, limit=128):
        if len(self.points) <= limit:
            return self.points
        return tuple(
            self.points[round(i * (len(self.points) - 1) / (limit - 1))] for i in range(limit)
        )


class RoutingBudgetError(RuntimeError):
    pass


def fingerprint(spec):
    return hashlib.sha256(canonical(spec)).hexdigest()


class RoadRouter:
    def __init__(self, spec):
        if spec.get("schema_version") != 1:
            raise ValueError("unsupported road model schema")
        validate_graph(spec["graph"])
        self.profile = Profile(**spec.get("profile", {}))
        self.spec = json.loads(canonical(spec))  # Own the model; caller mutation cannot alter it.
        self.fingerprint = fingerprint(self.spec)
        graph = self.spec["graph"]
        self.nodes = {row[0]: tuple(row[1:3]) for row in graph["nodes"]}
        self.signals = {row[0] for row in graph["nodes"] if row[3]}
        if (
            max(p[0] for p in self.nodes.values()) - min(p[0] for p in self.nodes.values()) > 0.5
            or max(p[1] for p in self.nodes.values()) - min(p[1] for p in self.nodes.values()) > 0.5
        ):
            raise ValueError("road router supports local extracts spanning <=.5 degrees")
        self.edges = tuple(tuple(edge) for edge in graph["edges"])
        self.outgoing, segments, self.restrictions = (
            defaultdict(list),
            defaultdict(list),
            defaultdict(list),
        )
        for index, (_, start, end, _, _) in enumerate(self.edges):
            self.outgoing[start].append(index)
            segments[tuple(sorted((start, end)))].append(index)
        self.segments = sorted(segments.items())
        for via, source, target, kind in graph["restrictions"]:
            self.restrictions[via, source].append((target, kind))
        self.spawn_nodes = tuple(sorted(self.outgoing))
        self.cache, self.snaps, self.stats = OrderedDict(), OrderedDict(), Counter()

    def _snap(self, point):
        if point in self.snaps:
            self.snaps.move_to_end(point)
            return self.snaps[point]
        lat, lon = point
        scale = max(0.001, math.cos(math.radians(lat)))
        best = None
        for (start, end), arcs in self.segments:
            a, b = self.nodes[start], self.nodes[end]
            ax, ay = (a[1] - lon) * scale, a[0] - lat
            bx, by = (b[1] - lon) * scale, b[0] - lat
            dx, dy = bx - ax, by - ay
            fraction = min(1, max(0, -(ax * dx + ay * dy) / max(1e-30, dx * dx + dy * dy)))
            projected = (a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction)
            if fraction <= 1e-9:
                fraction, projected = 0, a
            elif fraction >= 1 - 1e-9:
                fraction, projected = 1, b
            distance = distance_m(lat, lon, *projected)
            candidate = (distance, start, end, fraction, projected, tuple(arcs))
            if best is None or candidate[:3] < best[:3]:
                best = candidate
        result = best if best and best[0] <= self.profile.max_snap_m else None
        self.snaps[point] = result
        if len(self.snaps) > 1024:
            self.snaps.popitem(last=False)
        return result

    def _allowed(self, state, edge):
        previous, node, incoming = state
        way, _, target, _, _ = edge
        only = []
        for to_way, kind in self.restrictions[node, incoming]:
            if kind.startswith("only_"):
                only.append(to_way)
            elif to_way == way and (kind != "no_u_turn" or target == previous):
                return False
        return not only or all(way == target for target in only)

    def _leg(self, state, edge, fraction=1):
        previous, node, incoming = state
        way, _, target, length, speed = edge
        delay = self.profile.signal_delay_us if node in self.signals else 0
        if incoming is not None:
            delay += (
                self.profile.uturn_delay_us
                if previous == target
                else self.profile.turn_delay_us
                if incoming != way
                else 0
            )
        delay = math.ceil(delay * self.profile.slowdown)
        moving = math.ceil(length * fraction / speed * self.profile.slowdown * 1_000_000)
        return delay, max(1, moving)

    def route(self, start, end):
        start, end = tuple(start), tuple(end)
        validate_position(*start)
        validate_position(*end)
        self.stats["queries"] += 1
        key = start, end
        if key in self.cache:
            self.stats["cache_hits"] += 1
            self.cache.move_to_end(key)
            return self.cache[key]
        source, destination = self._snap(start), self._snap(end)
        if source is None or destination is None:
            self.stats["snap_misses"] += 1
            result = None
        elif start == end:
            result = Route((start,), ())
        else:
            result = self._search(start, end, source, destination)
            if result is None:
                self.stats["disconnected"] += 1
        self.cache[key] = result
        if len(self.cache) > 256:
            self.cache.popitem(last=False)
        return result

    def _search(self, start, end, source, destination):
        def connector(distance):
            return math.ceil(distance / self.profile.connector_speed_mps * 1_000_000)

        def append(parts, point, duration):
            if duration or point != parts[-1][0]:
                parts.append((point, max(1, duration)))

        prefix = [(start, 0)]
        append(prefix, source[4], connector(source[0]))
        suffix_us = connector(destination[0])
        best_cost, best_parts = math.inf, None
        heap, distances, parents, counter = [], {}, {}, 0

        def seed(state, parts):
            nonlocal counter
            cost = sum(duration for _, duration in parts)
            if cost < distances.get(state, math.inf):
                distances[state], parents[state] = cost, (None, parts)
                counter += 1
                heapq.heappush(heap, (cost, counter, state))

        # A snap exactly at a junction can enter any outgoing legal edge.
        if source[3] <= 1e-9 or source[3] >= 1 - 1e-9:
            node = source[1] if source[3] <= 1e-9 else source[2]
            seed((None, node, None), list(prefix))
        else:
            for index in source[5]:
                way, u, v, length, speed = self.edges[index]
                fraction = source[3] if u == source[1] else 1 - source[3]
                parts = list(prefix)
                append(
                    parts,
                    self.nodes[v],
                    math.ceil((1 - fraction) * length / speed * self.profile.slowdown * 1_000_000),
                )
                seed((u, v, way), parts)
        # Same directed segment needs no artificial trip to an intersection.
        if source[1:3] == destination[1:3]:
            for index in source[5]:
                edge = self.edges[index]
                s = source[3] if edge[1] == source[1] else 1 - source[3]
                d = destination[3] if edge[1] == source[1] else 1 - destination[3]
                if d >= s:
                    parts = list(prefix)
                    append(
                        parts,
                        destination[4],
                        math.ceil((d - s) * edge[3] / edge[4] * self.profile.slowdown * 1_000_000),
                    )
                    append(parts, end, suffix_us)
                    cost = sum(duration for _, duration in parts)
                    if cost < best_cost:
                        best_cost, best_parts = cost, parts
        settled = 0
        while heap:
            cost, _, state = heapq.heappop(heap)
            if cost != distances[state] or cost >= best_cost:
                continue
            settled += 1
            if settled > self.profile.max_settled:
                raise RoutingBudgetError("road search state budget exhausted")
            node = state[1]
            goals = []
            dest_node = (
                destination[1]
                if destination[3] <= 1e-9
                else destination[2]
                if destination[3] >= 1 - 1e-9
                else None
            )
            if node == dest_node:
                goals.append((suffix_us, [(end, suffix_us)]))
            elif dest_node is None:
                for index in destination[5]:
                    edge = self.edges[index]
                    if edge[1] == node and self._allowed(state, edge):
                        fraction = (
                            destination[3] if edge[1] == destination[1] else 1 - destination[3]
                        )
                        delay, moving = self._leg(state, edge, fraction)
                        goals.append(
                            (
                                delay + moving + suffix_us,
                                [
                                    (self.nodes[node], delay),
                                    (destination[4], moving),
                                    (end, suffix_us),
                                ],
                            )
                        )
            for extra, tail in goals:
                if cost + extra >= best_cost:
                    continue
                chain, current = [], state
                while current is not None:
                    previous, parts = parents[current]
                    chain.append(parts)
                    current = previous
                parts = [item for piece in reversed(chain) for item in piece]
                for point, duration in tail:
                    append(parts, point, duration)
                best_cost, best_parts = cost + extra, parts
            for index in self.outgoing[node]:
                edge = self.edges[index]
                if not self._allowed(state, edge):
                    continue
                delay, moving = self._leg(state, edge)
                target = (node, edge[2], edge[0])
                new_cost = cost + delay + moving
                if new_cost < distances.get(target, math.inf) and new_cost < best_cost:
                    distances[target] = new_cost
                    parts = []
                    if delay:
                        parts.append((self.nodes[node], delay))
                    parts.append((self.nodes[edge[2]], moving))
                    parents[target] = state, parts
                    counter += 1
                    heapq.heappush(heap, (new_cost, counter, target))
        if best_parts is None:
            return None
        return Route(
            tuple(point for point, _ in best_parts),
            tuple(duration for _, duration in best_parts[1:]),
            connector(source[0]) + suffix_us,
        )


def bind_routing(recipe, graph, profile=None, *, occupied_time=None):
    spec = {"schema_version": 1, "graph": graph, "profile": asdict(profile or Profile())}
    router = RoadRouter(spec)
    mode = occupied_time or ("observed" if recipe["kind"] == "historical" else "model")
    if mode not in {"observed", "model"}:
        raise ValueError("occupied time must be observed or model")
    bound = {
        **recipe,
        "routing": spec,
        "config": {**recipe["config"], "routing_hash": router.fingerprint},
        "scenario": {**recipe["scenario"], "movement": "road", "occupied_time": mode},
    }
    if len(canonical(bound)) > 3_800_000:
        raise ValueError("road recipe exceeds worker budget; use a smaller graph or dataset")
    return bound
