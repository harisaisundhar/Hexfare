"""Directed geometry, decision integration and leakage-resistant calibration workflows."""

import csv
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from hexfare.core.dispatch import Dispatcher
from hexfare.core.effects import Schedule, Solve
from hexfare.core.events import Register, Ride, Timer
from hexfare.core.model import Config
from hexfare.data.trips import normalize
from hexfare.routing.calibrate import calibrate, calibrated_profile, evaluate_calibration
from hexfare.routing.graph import graph_hash, import_osm, validate_graph
from hexfare.routing.road import Profile, RoadRouter, RoutingBudgetError, bind_routing
from hexfare.sim.artifacts import captured_execution, replay_bundle, save_bundle
from hexfare.sim.minimize import minimize
from hexfare.sim.recipe import evaluate
from hexfare.sim.runs import replay_run, save_run
from hexfare.sim.world import CapturedFailure, Recorder, Scenario, run_scenario, scenario_recipe
from hexfare.solver import solve

FIXTURE = Path(__file__).resolve().parents[1] / "examples/roads.osm"


def router(profile=None):
    return RoadRouter(
        {"schema_version": 1, "graph": import_osm(FIXTURE), "profile": asdict(profile or Profile())}
    )


def test_direction_partial_snaps_turns_and_conservative_import(tmp_path):
    road = router()
    a, b = (40.75, -73.9898), (40.75, -73.9892)
    forward, backward = road.route(a, b), road.route(b, a)
    assert backward.duration_us > 5 * forward.duration_us
    assert (40.751, -73.99) in backward.points
    assert forward.position(0.5) == pytest.approx((40.75, -73.9895))
    restricted = road.route(road.nodes[1], road.nodes[5])
    assert road.nodes[3] in restricted.points  # The direct 10→50 turn is prohibited.
    assert road.route((41, -74), road.nodes[1]) is None
    isolated_graph = {
        **road.spec["graph"],
        "edges": [e for e in road.edges if e[0] in {10, 50}],
        "restrictions": [],
    }
    isolated_graph["graph_hash"] = graph_hash(isolated_graph)
    isolated = RoadRouter(
        {"schema_version": 1, "graph": isolated_graph, "profile": asdict(Profile())}
    )
    assert isolated.route(road.nodes[2], road.nodes[1]) is None
    slower = router(Profile(slowdown=2))
    assert abs(
        slower.route(road.nodes[1], road.nodes[5]).duration_us - 2 * restricted.duration_us
    ) <= len(restricted.segment_us)
    assert not any(edge[0] == 60 for edge in road.edges)  # Private road cannot shortcut it.
    conditional = tmp_path / "conditional.osm"
    conditional.write_text(
        FIXTURE.read_text().replace(
            'k="restriction" v="no_straight_on"',
            'k="restriction:conditional" v="no_straight_on @ (Mo-Fr 08:00-18:00)"',
        )
    )
    conservative = RoadRouter(
        {"schema_version": 1, "graph": import_osm(conditional), "profile": asdict(Profile())}
    )
    assert road.nodes[3] in conservative.route(road.nodes[1], road.nodes[5]).points
    source = tmp_path / "unsupported.osm"
    source.write_text(
        FIXTURE.read_text().replace(
            'type="node" ref="2" role="via"', 'type="way" ref="20" role="via"'
        )
    )
    graph = import_osm(source)
    assert graph["import_counts"]["excluded_unsupported_restrictions"] == 1
    assert not {edge[0] for edge in graph["edges"]} & {10, 20, 50}
    graph["edges"][0] = list(graph["edges"][0])
    graph["edges"][0][3] += 1
    with pytest.raises(ValueError, match="checksum"):
        validate_graph(graph)


@pytest.mark.parametrize("policy", ["greedy", "batch"])
def test_matching_uses_road_time_instead_of_chord_distance(policy):
    road = router()
    actor = Dispatcher(Config(policy=policy, routing_hash=road.fingerprint), routing=road)
    actor.step(Register("near", 40.75, -73.9892), 0)
    actor.step(Register("fast", *road.nodes[4]), 0)
    effects = actor.step(Ride("r", "r", *road.nodes[1]), 1)
    if policy == "batch":
        timer = next(e for e in effects if isinstance(e, Schedule) and e.kind == "batch")
        effects = actor.step(Timer(timer.kind, timer.identity), timer.at_us)
        job = next(e for e in effects if isinstance(e, Solve))
        actor.step(solve(job), timer.at_us + 1)
    assert actor.holds[actor.requests["r"].hold_id].driver_id == "fast"


def test_road_movement_portable_replay_and_failure_reduction(tmp_path):
    sample = run_scenario(
        bind_routing(
            scenario_recipe(Scenario(drivers=40, riders=0, duration_us=1_000_000)),
            import_osm(FIXTURE),
        ),
        capture_frames=True,
    )
    try:
        assert sample["frames"][0]["stats"]["drivers"] == 40
        assert len(sample["frames"][0]["drivers"]) == 32
    finally:
        sample["tape"].close()
    recipe = bind_routing(
        scenario_recipe(
            Scenario(drivers=3, riders=6, duration_us=10_000_000, offer_loss=0, decline_rate=0)
        ),
        import_osm(FIXTURE),
    )
    result = run_scenario(recipe, capture_frames=True)
    try:
        assert result["metrics"]["completed"] > 0
        assert any(j["occupied_geometry"] for frame in result["frames"] for j in frame["journeys"])
        assert replay_run(save_run(tmp_path / "run", result))["verified"]
    finally:
        result["tape"].close()
    broken = {
        **recipe,
        "mutation_id": "expired_accept",
        "scenario": {**recipe["scenario"], "offer_delay_us": 3_000_000, "timer_delay_us": 1},
    }
    execution = evaluate(broken)
    bundle = save_bundle(tmp_path / "failure", execution, broken)
    reduced = minimize(bundle, tmp_path / "reduced", max_seconds=20)
    assert reduced["one_minimal"] and reduced["control_clean"]
    assert replay_bundle(reduced["bundle"])["verified"]


def test_search_budget_is_captured_not_reported_as_no_route(tmp_path):
    road = router(Profile(max_settled=1))
    with pytest.raises(RoutingBudgetError):
        road.route(road.nodes[1], road.nodes[5])
    recorder = Recorder(Dispatcher(Config(routing_hash=road.fingerprint), routing=road))
    try:
        with pytest.raises(CapturedFailure) as failure:
            recorder.route(road.nodes[1], road.nodes[5], "r", 0)
        bundle = save_bundle(tmp_path / "budget", captured_execution(failure.value))
        assert replay_bundle(bundle)["verified"]
        assert recorder.failure["phase"] == "routing"
    finally:
        recorder.tape.close()


def test_calibration_does_not_fit_heldout_targets(tmp_path):
    road = router()
    path = tmp_path / "trips.csv"
    endpoints = [(1, 5), (4, 2), (3, 1), (5, 4)] * 3

    def write(changed=()):
        with path.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                [
                    "pickup_datetime",
                    "dropoff_datetime",
                    "pickup_latitude",
                    "pickup_longitude",
                    "dropoff_latitude",
                    "dropoff_longitude",
                    "trip_distance",
                ]
            )
            for index, (a, b) in enumerate(endpoints, 1):
                route = road.route(road.nodes[a], road.nodes[b])
                start = datetime(2015, 1, 23, 18) + timedelta(seconds=index)
                seconds = route.duration_us / 1e6 * (4 if f"tlc-{index:08}" in changed else 2)
                writer.writerow(
                    [
                        start.isoformat(),
                        (start + timedelta(seconds=seconds)).isoformat(),
                        *road.nodes[a],
                        *road.nodes[b],
                        route.length_m / 1609.344,
                    ]
                )
        return normalize(path, start="2015-01-23T18:00:00", seconds=60)

    original = calibrate(road.spec["graph"], write())
    training = write()
    with pytest.raises(ValueError, match="must not overlap"):
        evaluate_calibration(road.spec["graph"], training, training, original)
    changed = calibrate(road.spec["graph"], write(original["heldout_ids"]))
    assert original["profile"] == changed["profile"]
    assert set(original["training_ids"]).isdisjoint(original["heldout_ids"])
    assert original["profile"]["slowdown"] == pytest.approx(2)
    assert original["heldout"]["fitted_absolute_error_s"]["mean"] < 0.001
    assert calibrated_profile(original, road.spec["graph"]).slowdown == pytest.approx(2)
    original["profile"]["slowdown"] = 4
    with pytest.raises(ValueError, match="checksum"):
        calibrated_profile(original, road.spec["graph"])
