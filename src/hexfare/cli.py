"""Small command surface. All generated evidence lives under the chosen output path."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from hexfare import __version__
from hexfare.core.model import Config
from hexfare.sim.world import Scenario, replay, simulate
from hexfare.storage import write_json


def brief(result: dict) -> dict:
    return {
        k: v
        for k, v in result.items()
        if k not in {"tape", "frames", "final_state", "demand", "pricing", "routing"}
    }


def road_model(args):
    from hexfare.routing.calibrate import calibrated_profile
    from hexfare.routing.graph import load_graph
    from hexfare.routing.road import Profile

    if not args.road_graph:
        if (
            args.travel_profile
            or args.slowdown is not None
            or args.max_snap_m is not None
            or args.occupied_time
        ):
            raise ValueError("road travel options require --road-graph")
        return None, None
    graph = load_graph(args.road_graph)
    if args.travel_profile:
        if args.slowdown is not None or args.max_snap_m is not None:
            raise ValueError("a calibrated profile cannot be silently overridden")
        profile = calibrated_profile(json.loads(Path(args.travel_profile).read_text()), graph)
    else:
        profile = Profile(
            slowdown=1 if args.slowdown is None else args.slowdown,
            max_snap_m=80 if args.max_snap_m is None else args.max_snap_m,
        )
    return graph, profile


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="hexfare",
        description="The replayable dispatch laboratory. Start with: hexfare lab",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Choose a task:
  Workspace   lab                         create, inspect and compare in the browser
  Run         sim, historical, serve, demo
  Inspect     view, replay, cluster-replay
  Compare     research, compare, bench-report
  Break       bugs, minimize, sweep, cluster-campaign
  Data        import-tlc, fetch-tlc, import-roads, fetch-roads,
              calibrate-travel, evaluate-travel
  Operations  cluster-serve, handoff-shard, bench, bench-multi, phase2-experiments

Existing command spellings remain supported. Use COMMAND --help for its options.""",
    )
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    lab = commands.add_parser("lab", help="open the local investigation workspace")
    lab.add_argument("--workspace", default="artifacts/lab", help="persistent workspace directory")
    lab.add_argument("--port", type=int, default=8788, help="loopback HTTP port")
    lab.add_argument(
        "--open",
        dest="open_paths",
        action="append",
        default=[],
        metavar="PATH",
        help="import an existing artifact; repeat to open several",
    )
    sim = commands.add_parser("sim", help="simulate an offline synthetic city")
    sim.add_argument("--seed", type=int, default=42)
    sim.add_argument("--drivers", type=int, default=100)
    sim.add_argument("--riders", type=int, default=160)
    sim.add_argument("--seconds", type=float, default=60)
    sim.add_argument("--policy", choices=["greedy", "batch"], default="greedy")
    sim.add_argument("--movement", choices=["linear", "static"], default="linear")
    sim.add_argument("--surge", action="store_true")
    sim.add_argument("--bundle", action="store_true", help="stream a portable run directory")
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
        ("serve", "run a local WebSocket authority (optional durable ledger)"),
        ("demo", "run a local live city and inspector"),
    ]:
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--port", type=int, default=8787)
        cmd.add_argument("--http-port", type=int, default=8788)
        cmd.add_argument(
            "--no-inspector",
            action="store_true",
            help="serve the dispatch protocol without an HTTP inspector",
        )
        cmd.add_argument("--drivers", type=int, default=60)
        cmd.add_argument("--policy", choices=["greedy", "batch"], default="greedy")
        cmd.add_argument("--event-loop", choices=["asyncio", "uvloop"], default="asyncio")
        if name == "serve":
            cmd.add_argument("--ledger-path", help="local SQLite durable ingress ledger")
            cmd.add_argument("--shard-id", help="stable identity for this durable authority")
            cmd.add_argument("--node-id", help="placement node; defaults to shard ID")
    view = commands.add_parser(
        "view", help="open a run, failure, study or campaign in the workspace"
    )
    cluster = commands.add_parser("cluster-serve", help="run local durable shard processes")
    cluster.add_argument("--ledger-path", required=True)
    cluster.add_argument("--shards", nargs="+", default=["s0", "s1"])
    cluster.add_argument("--port", type=int, default=8787)
    faults = commands.add_parser(
        "cluster-campaign", help="record deterministic durable fault schedules"
    )
    faults.add_argument("--out", required=True)
    faults.add_argument("--seeds", type=int, default=100)
    fault_replay = commands.add_parser(
        "cluster-replay", help="re-execute a portable fault campaign"
    )
    fault_replay.add_argument("path")
    view.add_argument("path")
    view.add_argument("--port", type=int, default=8788)
    view.add_argument("--workspace", default="artifacts/lab", help="persistent import workspace")
    bench = commands.add_parser("bench", help="open-loop local serving smoke measurement")
    bench.add_argument("--url", default="ws://127.0.0.1:8787")
    bench.add_argument("--drivers", type=int, default=100)
    bench.add_argument("--rate", type=float, default=10)
    bench.add_argument("--seconds", type=float, default=10)
    bench.add_argument("--out", default="artifacts/bench.json")
    multi = commands.add_parser("bench-multi", help="supervised synchronized process benchmark")
    multi.add_argument("--url", default="ws://127.0.0.1:8787")
    multi.add_argument("--drivers", type=int, default=10000)
    multi.add_argument("--workers", type=int, default=8)
    multi.add_argument("--seconds", type=float, default=10)
    multi.add_argument(
        "--rates", type=float, nargs="+", default=[25, 50, 100, 200, 300, 400, 500, 750, 1000]
    )
    multi.add_argument("--out", required=True)
    multi.add_argument("--event-loop", choices=["asyncio", "uvloop"], default="asyncio")
    multi.add_argument(
        "--manage-server", action="store_true", help="fresh local authority per rate"
    )
    multi.add_argument("--http-port", type=int, help="metrics port; required with --manage-server")
    multi.add_argument("--warmup-seconds", type=float, default=10)
    multi.add_argument(
        "--freeze-warmup",
        action="store_true",
        help="freeze long-lived warmup state in dedicated processes",
    )
    multi.add_argument(
        "--spin-us", type=int, default=0, help="bounded final rider scheduling spin [0,2000]"
    )
    phase2 = commands.add_parser(
        "phase2-experiments", help="matching, synthetic spike and index reports"
    )
    phase2.add_argument("--dataset", required=True)
    phase2.add_argument("--out", required=True)
    bench_report = commands.add_parser(
        "bench-report", help="export checksummed capacity evidence and plot"
    )
    bench_report.add_argument("path")
    bench_report.add_argument("--out", required=True)
    handoff = commands.add_parser("handoff-shard", help="fence and reassign a durable shard")
    handoff.add_argument("--ledger-path", required=True)
    handoff.add_argument("--shard-id", required=True)
    handoff.add_argument("--from-node", required=True)
    handoff.add_argument("--to-node", required=True)
    handoff.add_argument("--expected-epoch", type=int, required=True)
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
    for name, help_text in [
        ("fetch-tlc", "fetch a bounded official 2015 coordinate CSV"),
        ("import-tlc", "normalize a local coordinate CSV"),
    ]:
        cmd = commands.add_parser(name, help=help_text)
        if name == "import-tlc":
            cmd.add_argument("path")
        else:
            cmd.add_argument(
                "--bbox",
                type=float,
                nargs=4,
                metavar=("WEST", "SOUTH", "EAST", "NORTH"),
                help="require both endpoints inside the requested region",
            )
        cmd.add_argument(
            "--start", required=True, help="NY local time or an ISO timestamp with offset"
        )
        cmd.add_argument("--seconds", type=float, default=600)
        cmd.add_argument("--limit", type=int, default=1000)
        cmd.add_argument("--out", required=True)
    historical = commands.add_parser("historical", help="simulate normalized historical trips")
    historical.add_argument("path")
    historical.add_argument("--drivers", type=int, default=30)
    historical.add_argument("--seed", type=int, default=42)
    historical.add_argument("--policy", choices=["greedy", "batch"], default="greedy")
    historical.add_argument("--surge", action="store_true")
    historical.add_argument("--out", default="artifacts/historical")
    historical.add_argument("--failure-dir", default="artifacts/failures")
    study = commands.add_parser(
        "research", help="paired matching and surge experiment with run bundles"
    )
    study.add_argument(
        "--dataset",
        action="append",
        default=[],
        help="normalized dataset; repeat for multiple windows",
    )
    study.add_argument("--drivers", type=int, default=20)
    study.add_argument(
        "--riders", type=int, default=80, help="synthetic demand when no dataset is supplied"
    )
    study.add_argument("--seconds", type=float, default=120)
    study.add_argument("--seeds", type=int, default=2)
    study.add_argument(
        "--policies", nargs="+", choices=["greedy", "batch"], default=["greedy", "batch"]
    )
    study.add_argument("--run-seconds", type=float, default=120)
    study.add_argument("--out", default="artifacts/study")
    for cmd in (sim, historical, study):
        cmd.add_argument("--road-graph", help="frozen normalized motor graph")
        cmd.add_argument("--travel-profile", help="graph-bound calibration receipt")
        cmd.add_argument("--slowdown", type=float, help="explicit road-time multiplier [1,10]")
        cmd.add_argument(
            "--max-snap-m", type=float, help="maximum explicit access connector distance"
        )
        cmd.add_argument("--occupied-time", choices=["observed", "model"])
    roads = commands.add_parser("import-roads", help="normalize a bounded OSM XML motor graph")
    roads.add_argument("path")
    roads.add_argument("--out", required=True)
    roads.add_argument(
        "--retain-complete-ways",
        action="store_true",
        help="retain supplied road geometry beyond crop; bbox is not coverage",
    )
    fetch_roads = commands.add_parser("fetch-roads", help="fetch a small OSM XML extract")
    fetch_roads.add_argument(
        "--bbox", type=float, nargs=4, required=True, metavar=("WEST", "SOUTH", "EAST", "NORTH")
    )
    fetch_roads.add_argument("--out", required=True)
    fetch_roads.add_argument("--source", choices=["roads", "map"], default="roads")
    calibration = commands.add_parser(
        "calibrate-travel", help="fit slowdown on training trips and report held-out error"
    )
    calibration.add_argument("--road-graph", required=True)
    calibration.add_argument("--dataset", required=True)
    calibration.add_argument("--seed", type=int, default=0)
    calibration.add_argument("--out", required=True)
    evaluation = commands.add_parser(
        "evaluate-travel", help="evaluate a frozen profile on a separate date"
    )
    evaluation.add_argument("--road-graph", required=True)
    evaluation.add_argument("--training", required=True)
    evaluation.add_argument("--evaluation", required=True)
    evaluation.add_argument("--profile", required=True)
    evaluation.add_argument("--out", required=True)
    return root


def main() -> None:
    args = parser().parse_args()
    try:
        if args.command == "lab":
            from hexfare.lab.server import run as run_lab

            run_lab(args.workspace, args.port, args.open_paths)
            return
        if args.command in {"cluster-campaign", "cluster-replay"}:
            from hexfare.cluster.campaign import campaign
            from hexfare.cluster.campaign import replay as replay_campaign

            result = (
                campaign(args.out, args.seeds)
                if args.command == "cluster-campaign"
                else replay_campaign(args.path)
            )
            print(json.dumps(result, indent=2))
            return
        if args.command == "cluster-serve":
            from hexfare.cluster.gateway import run as run_cluster
            from hexfare.runtime import run as run_async

            run_async(run_cluster(args.ledger_path, tuple(args.shards), args.port), "asyncio")
            return
        if args.command == "handoff-shard":
            from hexfare.cluster.ledger import Ledger

            ledger = Ledger(args.ledger_path)
            try:
                version = ledger.handoff(
                    args.shard_id,
                    expected_epoch=args.expected_epoch,
                    from_node=args.from_node,
                    to_node=args.to_node,
                )
            finally:
                ledger.close()
            print(json.dumps({"shard": args.shard_id, "placement_version": version}))
            return
        if args.command == "bench-report":
            from hexfare.benchmark_report import export

            print(json.dumps(export(args.path, args.out), indent=2))
            return
        if args.command == "bench-multi":
            from hexfare.benchmark import multiprocess

            print(
                json.dumps(
                    multiprocess(
                        args.out,
                        url=args.url,
                        drivers=args.drivers,
                        rates=args.rates,
                        seconds=args.seconds,
                        workers=args.workers,
                        event_loop=args.event_loop,
                        manage_server=args.manage_server,
                        http_port=args.http_port,
                        spin_us=args.spin_us,
                        warmup_seconds=args.warmup_seconds,
                        freeze_warmup=args.freeze_warmup,
                    ),
                    indent=2,
                )
            )
            return
        if args.command == "phase2-experiments":
            from hexfare.phase2 import experiments

            print(json.dumps(experiments(args.out, args.dataset), indent=2))
            return
        if args.command == "sim":
            scenario = Scenario(
                seed=args.seed,
                drivers=args.drivers,
                riders=args.riders,
                duration_us=int(args.seconds * 1_000_000),
                offer_delay_us=(
                    None if args.offer_delay_ms is None else int(args.offer_delay_ms * 1000)
                ),
                timer_delay_us=int(args.timer_delay_ms * 1000),
                movement=args.movement,
                surge=args.surge,
            )
            graph, profile = road_model(args)
            if graph is not None:
                from hexfare.routing.road import bind_routing
                from hexfare.sim.world import run_scenario, scenario_recipe

                if args.movement == "static":
                    raise ValueError("road routing requires road movement; omit --movement static")
                recipe = bind_routing(
                    scenario_recipe(
                        scenario, Config(policy=args.policy), mutation_id=args.mutation
                    ),
                    graph,
                    profile,
                    occupied_time=args.occupied_time,
                )
                if args.bundle:
                    from hexfare.sim.runs import run_to_directory

                    result = run_to_directory(recipe, args.out)
                else:
                    result = run_scenario(recipe, capture_frames=True)
                    tape = result["tape"]
                    try:
                        result["tape"] = list(tape)
                        write_json(args.out, result)
                    finally:
                        tape.close()
            elif args.bundle:
                from hexfare.sim.runs import run_to_directory
                from hexfare.sim.world import scenario_recipe

                result = run_to_directory(
                    scenario_recipe(
                        scenario, Config(policy=args.policy), mutation_id=args.mutation
                    ),
                    args.out,
                )
            else:
                result = simulate(scenario, Config(policy=args.policy), mutation_id=args.mutation)
                write_json(args.out, result)
            print(json.dumps(brief(result), indent=2))
        elif args.command == "replay":
            path = Path(args.path)
            value = (
                json.loads((path / "manifest.json").read_text())
                if path.is_dir()
                else json.loads(path.read_text())
            )
            if value.get("schema_version") == 3:
                from hexfare.sim.runs import replay_run

                result = replay_run(path)
            elif value.get("schema_version") == 2:
                from hexfare.sim.artifacts import replay_bundle

                result = replay_bundle(path)
            else:
                result = replay(value)
            print(json.dumps(result, indent=2))
        elif args.command == "fetch-tlc":
            from hexfare.data.trips import fetch_tlc

            print(
                json.dumps(
                    fetch_tlc(
                        args.out,
                        start=args.start,
                        seconds=args.seconds,
                        limit=args.limit,
                        bbox=args.bbox,
                    ),
                    indent=2,
                )
            )
        elif args.command == "import-tlc":
            from hexfare.data.trips import normalize

            workload = normalize(
                args.path, start=args.start, seconds=args.seconds, limit=args.limit
            )
            write_json(args.out, workload)
            print(json.dumps({k: v for k, v in workload.items() if k != "trips"}, indent=2))
        elif args.command == "historical":
            from hexfare.data.trips import load_workload
            from hexfare.sim.runs import run_to_directory
            from hexfare.sim.world import historical_recipe

            recipe = historical_recipe(
                load_workload(args.path),
                drivers=args.drivers,
                seed=args.seed,
                config=Config(policy=args.policy),
                surge=args.surge,
            )
            graph, profile = road_model(args)
            if graph is not None:
                from hexfare.routing.road import bind_routing

                recipe = bind_routing(recipe, graph, profile, occupied_time=args.occupied_time)
            print(json.dumps(run_to_directory(recipe, args.out), indent=2))
        elif args.command == "research":
            from hexfare.studies import research

            graph, profile = road_model(args)
            result = research(
                args.out,
                datasets=args.dataset,
                seeds=args.seeds,
                drivers=args.drivers,
                riders=args.riders,
                seconds=args.seconds,
                policies=args.policies,
                run_seconds=args.run_seconds,
                graph=graph,
                travel_profile=profile,
                occupied_time=args.occupied_time,
            )
            print(json.dumps({k: v for k, v in result.items() if k != "runs"}, indent=2))
            if result["status"] != "complete":
                raise SystemExit(130 if result["status"] == "interrupted" else 1)
        elif args.command == "import-roads":
            from hexfare.routing.graph import import_osm

            graph = import_osm(args.path, retain_complete_ways=args.retain_complete_ways)
            write_json(args.out, graph)
            print(
                json.dumps(
                    {
                        "graph_hash": graph["graph_hash"],
                        "nodes": len(graph["nodes"]),
                        "directed_edges": len(graph["edges"]),
                        "import_counts": graph["import_counts"],
                    },
                    indent=2,
                )
            )
        elif args.command == "fetch-roads":
            from hexfare.routing.graph import fetch_osm

            print(json.dumps(fetch_osm(args.out, args.bbox, source=args.source), indent=2))
        elif args.command == "calibrate-travel":
            from hexfare.data.trips import load_workload
            from hexfare.routing.calibrate import calibrate
            from hexfare.routing.graph import load_graph

            result = calibrate(
                load_graph(args.road_graph), load_workload(args.dataset), seed=args.seed
            )
            write_json(args.out, result)
            print(json.dumps(result, indent=2))
        elif args.command == "evaluate-travel":
            from hexfare.data.trips import load_workload
            from hexfare.routing.calibrate import evaluate_calibration
            from hexfare.routing.graph import load_graph

            receipt = json.loads(Path(args.profile).read_text())
            result = evaluate_calibration(
                load_graph(args.road_graph),
                load_workload(args.training),
                load_workload(args.evaluation),
                receipt,
            )
            write_json(args.out, result)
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
            from hexfare.runtime import run as run_async
            from hexfare.server.host import run

            run_async(
                run(
                    args.port,
                    None if args.no_inspector else args.http_port,
                    demo_drivers=args.drivers if args.command == "demo" else 0,
                    policy=args.policy,
                    ledger_path=getattr(args, "ledger_path", None),
                    shard_id=getattr(args, "shard_id", None),
                    node_id=getattr(args, "node_id", None),
                ),
                args.event_loop,
            )
        elif args.command == "view":
            from hexfare.server.viewer import serve_replay

            serve_replay(Path(args.path), args.port, args.workspace)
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
