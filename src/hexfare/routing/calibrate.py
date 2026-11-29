"""Global slowdown fit with a target-independent split and explicit held-out coverage."""

import hashlib
from dataclasses import asdict, replace
from statistics import median

from hexfare.data.trips import validate_workload
from hexfare.routing.road import Profile, RoadRouter, fingerprint
from hexfare.sim.metrics import quantiles


def calibrate(graph, workload, *, seed=0, profile=None):
    trips = validate_workload(workload)
    if type(seed) is not int:
        raise ValueError("split seed must be an integer")
    profile = profile or Profile()
    if profile.slowdown != 1:
        raise ValueError("calibration requires an unscaled base profile")
    ordered = sorted(
        trips, key=lambda t: hashlib.sha256(f"{seed}:{t.request_id}".encode()).digest()
    )[:1000]
    split = int(len(ordered) * 0.7)
    train_ids = {t.request_id for t in ordered[:split]}
    router = RoadRouter({"schema_version": 1, "graph": graph, "profile": asdict(profile)})
    rows, missing = [], []
    for trip in ordered:
        route = router.route(
            (trip.pickup_lat, trip.pickup_lon), (trip.dropoff_lat, trip.dropoff_lon)
        )
        if route is None or route.duration_us <= route.access_us:
            missing.append(trip.request_id)
            continue
        rows.append(
            {
                "request_id": trip.request_id,
                "observed_us": trip.duration_us,
                "base_us": route.duration_us,
                "access_us": route.access_us,
                "training": trip.request_id in train_ids,
            }
        )
    training, holdout = [r for r in rows if r["training"]], [r for r in rows if not r["training"]]
    if len(training) < 3 or not holdout:
        raise ValueError(
            f"insufficient routed calibration data: {len(training)} train, "
            f"{len(holdout)} held out; {len(missing)} unavailable"
        )
    fitted = replace(
        profile,
        slowdown=max(
            1,
            min(
                10,
                median(
                    (r["observed_us"] - r["access_us"]) / (r["base_us"] - r["access_us"])
                    for r in training
                ),
            ),
        ),
    )
    calibrated = RoadRouter({"schema_version": 1, "graph": graph, "profile": asdict(fitted)})
    # Evaluate the fitted router independently, retaining integer cost rounding.
    predictions = {}
    by_id = {t.request_id: t for t in ordered}
    for row in holdout:
        trip = by_id[row["request_id"]]
        route = calibrated.route(
            (trip.pickup_lat, trip.pickup_lon), (trip.dropoff_lat, trip.dropoff_lon)
        )
        predictions[trip.request_id] = route.duration_us
    result = {
        "schema_version": 1,
        "kind": "road_calibration",
        "graph_hash": graph["graph_hash"],
        "dataset_hash": workload["dataset_hash"],
        "split_seed": seed,
        "split_rule": "SHA-256(seed:source-row-id), first 70% training; at most 1000 sampled rows",
        "base_profile": asdict(profile),
        "profile": asdict(fitted),
        "training_ids": [r["request_id"] for r in training],
        "heldout_ids": [r["request_id"] for r in holdout],
        "unavailable_ids": missing,
        "coverage": {
            "sampled": len(ordered),
            "routed": len(rows),
            "unavailable": len(missing),
            "unsampled": len(trips) - len(ordered),
        },
        "heldout": {
            "base_absolute_error_s": quantiles(
                [abs(r["base_us"] - r["observed_us"]) / 1e6 for r in holdout]
            ),
            "fitted_absolute_error_s": quantiles(
                [abs(predictions[r["request_id"]] - r["observed_us"]) / 1e6 for r in holdout]
            ),
            "fitted_absolute_percentage_error": quantiles(
                [
                    abs(predictions[r["request_id"]] - r["observed_us"]) / r["observed_us"]
                    for r in holdout
                ]
            ),
        },
        "limitations": [
            "Slowdown is fitted only on training occupied trips, bounded to [1,10].",
            "Held-out error is conditional on routed endpoints; unavailable trips remain counted.",
            "Small samples/global factors do not establish calibrated pickup ETA or live traffic.",
            "Training source rows and evaluation dates must be separated for substantive studies.",
        ],
    }
    result["calibration_hash"] = fingerprint(result)
    return result


def calibrated_profile(receipt, graph):
    expected = fingerprint({k: v for k, v in receipt.items() if k != "calibration_hash"})
    if (
        receipt.get("kind") != "road_calibration"
        or receipt.get("schema_version") != 1
        or receipt.get("calibration_hash") != expected
        or receipt["graph_hash"] != graph["graph_hash"]
    ):
        raise ValueError("calibration receipt checksum or graph mismatch")
    return Profile(**receipt["profile"])
