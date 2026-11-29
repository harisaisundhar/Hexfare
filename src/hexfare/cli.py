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
    sim.add_argument("--offer-delay-ms", type=float, help="fixed synthetic offer reply delay")
    sim.add_argument("--timer-delay-ms", type=float, default=0, help="synthetic timer delivery lag")
    sim.add_argument(
        "--mutation",
        choices=["expired_accept"],
        help="deliberately broken simulator implementation; never enabled in serving",
    )
    sim.add_argument("--out", default="artifacts/city.json")
    sim.add_argument("--failure-dir", default="artifacts/failures")
    replay_cmd = commands.add_parser("replay", help="verify an ingress tape and final state digest")
    replay_cmd.add_argument("path")
    sweep = commands.add_parser("sweep", help="bounded deterministic correctness sweep")
    sweep.add_argument("--seeds", type=int, default=20)
    sweep.add_argument("--start", type=int, default=0)
    sweep.add_argument("--out", default="artifacts/sweep.json")
    sweep.add_argument("--failure-dir", default="artifacts/failures")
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
    bugs.add_argument("--failure-dir", default="artifacts/failures")
    minimize = commands.add_parser("minimize", help="reduce a captured scenario failure recipe")
    minimize.add_argument("path")
    minimize.add_argument("--out", required=True)
    minimize.add_argument("--max-runs", type=int, default=200)
    minimize.add_argument("--max-seconds", type=float, default=60)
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
                    offer_delay_us=(
                        None if args.offer_delay_ms is None else int(args.offer_delay_ms * 1000)
                    ),
                    timer_delay_us=int(args.timer_delay_ms * 1000),
                ),
                Config(policy=args.policy),
                mutation_id=args.mutation,
            )
            write_json(args.out, result)
            print(json.dumps(brief(result), indent=2))
        elif args.command == "replay":
            path = Path(args.path)
            value = None if path.is_dir() else json.loads(path.read_text())
            if value is None or value.get("schema_version") == 2:
                from hexfare.sim.artifacts import replay_bundle

                result = replay_bundle(path)
            else:
                result = replay(value)
            print(json.dumps(result, indent=2))
        elif args.command == "minimize":
            from hexfare.sim.minimize import minimize

            result = minimize(
                args.path, args.out, max_runs=args.max_runs, max_seconds=args.max_seconds
            )
            print(json.dumps(result, indent=2))
            if result["status"] == "interrupted":
                raise SystemExit(130)
            if not result["one_minimal"]:
                raise SystemExit(1)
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
                write_json(
                    args.out,
                    {
                        "schema_version": 1,
                        "status": "in_progress",
                        "completed": len(receipts),
                        "receipts": receipts,
                    },
                )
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
            from hexfare.sim.artifacts import save_bundle
            from hexfare.sim.bugs import corpus
            from hexfare.sim.recipe import directed, evaluate

            result = corpus()
            for case in result["cases"]:
                recipe = directed(case["id"])
                execution = evaluate(recipe)
                case["failure_bundle"] = str(save_bundle(args.failure_dir, execution, recipe))
            write_json(args.out, result)
            print(json.dumps(result, indent=2))
            if result["detected"] != result["required"]:
                raise RuntimeError("a required mutation was not detected")
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception as exc:
        from hexfare.sim.world import CapturedFailure, IncompleteCapture

        if isinstance(exc, (CapturedFailure, IncompleteCapture)):
            from hexfare.sim.artifacts import captured_execution, save_bundle

            try:
                bundle = save_bundle(
                    getattr(args, "failure_dir", "artifacts/failures"), captured_execution(exc)
                )
                if isinstance(exc, IncompleteCapture):
                    print(
                        f"FAIL {exc}\nIncomplete evidence (not replayable): {bundle}",
                        file=sys.stderr,
                    )
                else:
                    print(f"FAIL {exc}\nReplay: hexfare replay {bundle}", file=sys.stderr)
                if args.command == "sweep":
                    write_json(
                        args.out,
                        {
                            "schema_version": 1,
                            "status": "failed",
                            "attempted": len(receipts) + 1,
                            "completed": len(receipts),
                            "failed_seed": seed,
                            "failure_bundle": str(bundle),
                            "receipts": receipts,
                        },
                    )
            except Exception as recording_error:
                print(f"FAIL {exc}; artifact recording failed: {recording_error}", file=sys.stderr)
                raise SystemExit(2) from recording_error
            finally:
                exc.recorder.tape.close()
            raise SystemExit(2 if isinstance(exc, IncompleteCapture) else 1) from exc
        print(f"hexfare: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
