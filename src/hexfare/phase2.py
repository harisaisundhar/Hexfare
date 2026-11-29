"""Reproducible exploratory Phase 2 experiments and publication-portable figures."""

import copy
from pathlib import Path

from hexfare.core.model import Config
from hexfare.data.trips import _hash, load_workload
from hexfare.index_study import index_study
from hexfare.sim.metrics import quantiles
from hexfare.sim.runs import save_run
from hexfare.sim.world import historical_recipe, run_scenario
from hexfare.storage import write_json


def experiments(output, dataset):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    workload = load_workload(dataset)
    if workload["duration_us"] > 600_000_000:
        raise ValueError("experiment input window must be at most ten minutes")
    reports = {}
    for experiment, arms in (
        ("matching", (("greedy", False, 2000), ("batch", False, 2000))),
        ("surge", (("greedy", False, 2000), ("greedy", True, 2000), ("greedy", False, 1000))),
    ):
        source = copy.deepcopy(workload)
        if experiment == "surge":
            # Deliberately synthetic event sensitivity, not a reconstructed MSG event.
            for i, trip in enumerate(source["trips"]):
                trip["at_us"] = 30_000_000 + i * 100_000
                trip["dropoff_lat"] += 40.7505 - trip["pickup_lat"]
                trip["dropoff_lon"] += -73.9934 - trip["pickup_lon"]
                trip["pickup_lat"], trip["pickup_lon"] = 40.7505, -73.9934
            source["duration_us"] = max(120_000_000, len(source["trips"]) * 100_000 + 60_000_000)
            source["selection"] = (
                "Synthetic MSG-location spike using observed destination/duration templates"
            )
            source["dataset_hash"] = _hash(source)
        report = {
            "experiment": experiment,
            "dataset_hash": source["dataset_hash"],
            "limitations": [
                "Exploratory model experiment; no causal or population claim.",
                "Straight-line pickup model; conditional waits can select different cohorts.",
                "Surge price response is uncalibrated; event arrivals are synthetic.",
            ],
            "runs": [],
        }
        figure, axes = plt.subplots(
            2 if experiment == "surge" else 1,
            2,
            figsize=(10, 7 if experiment == "surge" else 4),
            constrained_layout=True,
        )
        axes = axes.flatten()
        for policy, surge, radius in arms:
            name = f"{policy}-surge-{surge}-radius-{radius}"
            recipe = historical_recipe(
                source,
                drivers=20,
                seed=0,
                config=Config(policy=policy, radius_m=radius),
                surge=surge,
            )
            result = run_scenario(recipe, capture_frames=True)
            try:
                save_run(output / f"{experiment}-{name}", result)
                waits = [
                    (
                        a["committed_us"]
                        - next(
                            r["created_us"]
                            for r in result["final_state"]["requests"]
                            if r["request_id"] == a["request_id"]
                        )
                    )
                    / 1000
                    + a["pickup_ms"]
                    for a in result["final_state"]["assignments"]
                ]
                row = {
                    "arm": name,
                    "metrics": result["metrics"],
                    "wait_ms": quantiles(waits),
                    "workload_hash": result["workload_hash"],
                    "trace_hash": result["trace_hash"],
                    "pricing": result["pricing"],
                    "conditional_wait_p90_ms": sorted(waits)[int((len(waits) - 1) * 0.9)]
                    if waits
                    else None,
                    "time_series": [
                        {
                            "at_us": f["time_us"],
                            "idle": f["stats"]["idle"],
                            "potential_demand": f["stats"]["demand"],
                            "committed": f["stats"]["committed"],
                            "not_yet_committed": f["stats"]["demand"] - f["stats"]["committed"],
                        }
                        for f in result["frames"]
                    ],
                }
                report["runs"].append(row)
                frames = result["frames"]
                if experiment == "surge":
                    assignments = result["final_state"]["assignments"]
                    durations = {t["request_id"]: t["duration_us"] for t in source["trips"]}
                    for point in row["time_series"]:
                        now = point["at_us"]
                        recent = [
                            a for a in assignments if now - 60_000_000 < a["committed_us"] <= now
                        ]
                        point["pickup_s"] = (
                            sum(a["pickup_ms"] for a in recent) / len(recent) / 1000
                            if recent
                            else None
                        )
                        point["completions_last_minute"] = sum(
                            now - 60_000_000
                            < a["committed_us"] + a["pickup_ms"] * 1000 + durations[a["request_id"]]
                            <= now
                            for a in assignments
                        )
                    for axis, key in ((axes[2], "completions_last_minute"), (axes[3], "pickup_s")):
                        axis.plot(
                            [p["at_us"] / 1e6 for p in row["time_series"]],
                            [p[key] for p in row["time_series"]],
                            label=name,
                        )
                    axes[0].plot(
                        [f["time_us"] / 1e6 for f in frames],
                        [f["stats"]["idle"] for f in frames],
                        label=name,
                    )
                    axes[1].plot(
                        [f["time_us"] / 1e6 for f in frames],
                        [p["not_yet_committed"] for p in row["time_series"]],
                        label=name,
                    )
                else:
                    axes[0].bar(name, result["metrics"]["commit_fraction"])
                    axes[1].bar(name, (row["wait_ms"]["mean"] or 0) / 1000)
            finally:
                result["tape"].close()
        if len({r["workload_hash"] for r in report["runs"]}) != 1:
            raise AssertionError("experiment arms changed exogenous workload")
        axes[0].set_ylabel("Idle drivers" if experiment == "surge" else "Commit fraction")
        axes[1].set_ylabel(
            "Potential demand not yet committed"
            if experiment == "surge"
            else "Conditional mean pickup wait (s)"
        )
        if experiment == "surge":
            axes[2].set_ylabel("Completions in preceding minute")
            axes[3].set_ylabel("Conditional mean pickup ETA, last minute (s)")
        for ax in axes:
            ax.set_xlabel("Simulation time (s)" if experiment == "surge" else "Arm")
            if experiment == "surge":
                ax.legend(fontsize=6)
            else:
                ax.tick_params(axis="x", labelrotation=15, labelsize=7)
        figure.savefig(output / f"{experiment}.png", dpi=160)
        plt.close(figure)
        write_json(output / f"{experiment}.json", report)
        reports[experiment] = report
    report = index_study(output / "index.json")
    figure, ax = plt.subplots(figsize=(7, 4), constrained_layout=True)
    for name in ("h3", "geohash", "rtree"):
        rows = [r for r in report["results"] if r["index"] == name]
        ax.plot(
            [r["radius_m"] for r in rows],
            [r["query_us"]["mean"] for r in rows],
            marker="o",
            label=name,
        )
    ax.set(
        xlabel="Query radius (m)",
        ylabel="Mean query time (µs)",
        title="10,000 points; exact distance filtering",
    )
    ax.legend()
    figure.savefig(output / "index.png", dpi=160)
    plt.close(figure)
    return {"output": str(output), "experiments": ["matching", "surge", "index"]}
