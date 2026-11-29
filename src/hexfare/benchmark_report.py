"""Portable capacity evidence export; plotting happens after measurement processes exit."""

import gzip
import hashlib
import json
import shutil
from pathlib import Path

from hexfare.benchmark import capacity_bracket
from hexfare.storage import write_json


def export(source, output):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    source, output = Path(source), Path(output)
    report = json.loads((source / "report.json").read_text())
    bracket = capacity_bracket(report["runs"])
    if report.get("capacity_bracket") != bracket:
        raise ValueError("recorded capacity bracket disagrees with measured observations")
    output.mkdir(parents=True, exist_ok=False)
    for path in sorted(source.iterdir()):
        if path.name.endswith(".result.json"):
            (output / (path.name + ".gz")).write_bytes(gzip.compress(path.read_bytes(), mtime=0))
        elif path.name == "report.json" or (
            path.suffix in {".prom", ".log", ".ready"} and path.stat().st_size
        ):
            shutil.copyfile(path, output / path.name)
    figure, axes = plt.subplots(1, 2, figsize=(10, 4), constrained_layout=True)
    for valid, passed, color, label in (
        (True, True, "#18794e", "Valid pass"),
        (True, False, "#c9372c", "Valid service miss"),
        (False, False, "#6b778c", "Invalid generator"),
    ):
        rows = [
            r
            for r in report["runs"]
            if r["generator_valid"] == valid and r["matching_gate_passed"] == passed
        ]
        if not rows:
            continue
        axes[0].scatter(
            [r["rate"] for r in rows],
            [(r["terminal_latency_us"]["p99"] or 0) / 1000 for r in rows],
            color=color,
            label=label,
        )
        axes[1].scatter(
            [r["rate"] for r in rows],
            [r["commit_fraction"] for r in rows],
            color=color,
            label=label,
        )
    axes[0].axhline(50, color="#333333", linestyle="--", label="50 ms target")
    axes[1].axhline(0.99, color="#333333", linestyle="--", label="99% target")
    axes[1].set_ylim(0, 1.02)
    axes[1].set_yticks([0, 0.25, 0.5, 0.75, 1])
    for axis in axes:
        if bracket:
            axis.axvspan(
                bracket["passing_rate"], bracket["failing_rate"], alpha=0.1, color="#2684ff"
            )
        axis.set_xlabel("Offered rider requests/s")
        axis.legend(fontsize=8)
    axes[0].set_ylabel("Intended-time terminal p99 (ms)")
    axes[1].set_ylabel("Committed / all intended requests")
    figure.suptitle(
        f"{report['drivers']:,} drivers at 1 Hz; {report['workers']} workers; "
        f"{report['seconds']:g}s arms; {report.get('gc_mode', 'default')}"
    )
    figure.savefig(output / "load.png", dpi=160)
    plt.close(figure)
    files = {}
    for path in sorted(output.iterdir()):
        files[path.name] = {
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    write_json(
        output / "manifest.json", {"schema_version": 1, "files": files, "capacity_bracket": bracket}
    )
    return {"output": str(output), "capacity_bracket": bracket, "files": len(files)}
