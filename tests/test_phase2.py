import pytest

from hexfare.benchmark import aggregate
from hexfare.geo.index import distance_m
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
