"""Small command surface. All generated evidence lives under the chosen output path."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from hexfare import __version__
from hexfare.core.model import Config
from hexfare.sim.world import Scenario, replay, simulate


def write_json(path: str | Path, value) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # The temp file stays on the same filesystem; readers see complete artifacts.
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n")
    temporary.replace(target)


def brief(result: dict) -> dict:
    return {k: v for k, v in result.items() if k not in {"tape", "frames", "final_state"}}


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="hexfare", description="The replayable dispatch laboratory")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    sim = commands.add_parser("sim", help="simulate an offline synthetic city")
    sim.add_argument("--seed", type=int, default=42)
    sim.add_argument("--drivers", type=int, default=100)
    sim.add_argument("--riders", type=int, default=160)
    sim.add_argument("--seconds", type=float, default=60)
    sim.add_argument("--policy", choices=["greedy", "batch"], default="greedy")
    sim.add_argument("--out", default="artifacts/city.json")
    replay_cmd = commands.add_parser("replay", help="verify an ingress tape and final state digest")
    replay_cmd.add_argument("path")
    sweep = commands.add_parser("sweep", help="bounded deterministic correctness sweep")
    sweep.add_argument("--seeds", type=int, default=20)
    sweep.add_argument("--start", type=int, default=0)
    sweep.add_argument("--out", default="artifacts/sweep.json")
    for name, help_text in [
        ("serve", "run the ephemeral WebSocket authority"),
        ("demo", "run a local live city and inspector"),
    ]:
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--port", type=int, default=8787)
        cmd.add_argument("--http-port", type=int, default=8788)
        cmd.add_argument("--drivers", type=int, default=60)
    view = commands.add_parser("view", help="inspect a simulation replay in the browser")
    view.add_argument("path")
    view.add_argument("--port", type=int, default=8788)
    bench = commands.add_parser("bench", help="open-loop local serving smoke measurement")
    bench.add_argument("--url", default="ws://127.0.0.1:8787")
    bench.add_argument("--drivers", type=int, default=100)
    bench.add_argument("--rate", type=float, default=10)
    bench.add_argument("--seconds", type=float, default=10)
    bench.add_argument("--out", default="artifacts/bench.json")
    bugs = commands.add_parser("bugs", help="demonstrate directed domain mutation detection")
    bugs.add_argument("--out", default="artifacts/bugs.json")
    compare = commands.add_parser("compare", help="paired synthetic greedy/batch experiment")
    compare.add_argument("--seeds", type=int, default=3)
    compare.add_argument("--out", default="artifacts/matching.json")
    return root


def main() -> None:
    args = parser().parse_args()
    try:
        if args.command == "sim":
            result = simulate(
                Scenario(
                    seed=args.seed,
                    drivers=args.drivers,
                    riders=args.riders,
                    duration_us=int(args.seconds * 1_000_000),
                ),
                Config(policy=args.policy),
            )
            write_json(args.out, result)
            print(json.dumps(brief(result), indent=2))
        elif args.command == "replay":
            print(json.dumps(replay(json.loads(Path(args.path).read_text())), indent=2))
        elif args.command == "sweep":
            if not 1 <= args.seeds <= 10_000:
                raise ValueError("seed count must be between 1 and 10,000")
            receipts = []
            for seed in range(args.start, args.start + args.seeds):
                result = simulate(
                    Scenario(seed=seed, drivers=20, riders=30, duration_us=10_000_000)
                )
                replay(result)
                receipts.append(brief(result))
            result = {
                "schema_version": 1,
                "runs": len(receipts),
                "violations": 0,
                "receipts": receipts,
            }
            write_json(args.out, result)
            print(json.dumps({k: v for k, v in result.items() if k != "receipts"}, indent=2))
        elif args.command in {"serve", "demo"}:
            from hexfare.server.host import run

            asyncio.run(
                run(
                    args.port,
                    args.http_port,
                    demo_drivers=args.drivers if args.command == "demo" else 0,
                )
            )
        elif args.command == "view":
            from hexfare.server.viewer import serve_replay

            serve_replay(Path(args.path), args.port)
        elif args.command == "bench":
            from hexfare.load import benchmark

            result = asyncio.run(benchmark(args.url, args.drivers, args.rate, args.seconds))
            write_json(args.out, result)
            print(json.dumps(result, indent=2))
        elif args.command == "compare":
            from hexfare.experiments import compare_matching

            result = compare_matching(args.seeds)
            write_json(args.out, result)
            print(json.dumps(result, indent=2))
        elif args.command == "bugs":
            from hexfare.sim.bugs import corpus

            result = corpus()
            write_json(args.out, result)
            print(json.dumps(result, indent=2))
            if result["detected"] != result["required"]:
                raise RuntimeError("a required mutation was not detected")
    except KeyboardInterrupt:
        pass
    except (ValueError, RuntimeError, OSError, AssertionError) as exc:
        print(f"hexfare: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
