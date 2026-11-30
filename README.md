# Hexfare

**A city you can replay.** One dispatch core runs in a virtual-time simulator and a real WebSocket
server. Follow a request from offer to commitment, inject failures, and verify the exact recorded
execution.

Status: **0.1.0 alpha — end-to-end single-authority research laboratory**. Fetch or import demand,
simulate movement, compare policies, inspect decisions and verify execution. Restarting the serving
authority starts a fresh world; active trips are not recovered. See [design](docs/DESIGN.md) and
[implementation status](docs/IMPLEMENTATION.md) for the current boundary and next increments.

## Start a city

Python 3.13+ and [uv](https://docs.astral.sh/uv/) are required. The local implementation is verified
on Python 3.15.2; the CI configuration targets 3.13 and 3.15.

```sh
uv sync --extra serve --extra matching
uv run hexfare demo
```

Open **http://127.0.0.1:8788**. The offline SVG inspector shows driver eligibility, holds,
assignments and recent decisions. Select a driver to inspect its obligation. All actors are
synthetic; no map service, API key or historical dataset is needed.

## Simulate and replay

```sh
uv run hexfare sim --seed 42 --out artifacts/city.json
uv run hexfare replay artifacts/city.json
uv run hexfare view artifacts/city.json
```

Replay checks every recorded ingress/effect row, periodic state hashes and the final-state digest.
The viewer supports pause, step and seek. Keep the artifact with its configuration and environment;
exact replay is scoped to compatible code and dependencies.

```sh
uv run hexfare sweep --seeds 20
uv run hexfare bugs
uv run hexfare sim --policy batch --seed 42 --out artifacts/batch.json
uv run hexfare compare --seeds 3
```

`bugs` currently demonstrates two directed mutations with matching checkers and clean controls.
It also writes a checksummed failure bundle per case and prints its path. Reproduce and reduce one:

```sh
uv run hexfare replay artifacts/failures/failure-<id>
uv run hexfare minimize artifacts/failures/failure-<id> --out artifacts/reduced
```

Reduction supports directed recipes and general synthetic driver/request groups under greedy or
batch matching. It regenerates consequences, preserves the failure fingerprint and verifies the
reduced case three times. Mutants also require a healthy control. Time/run budgets are finite;
incomplete reductions never claim minimality. Legacy successful v1 replay files remain supported.
Execution-code changes require regenerating bundles or using the original checkout for exact replay.
New bundles use an execution hash: changes confined to the inspector, CLI or study orchestration
do not invalidate dispatch replay. Older bundles retain their original whole-source compatibility rule.

For an end-to-end synthetic example, deliberately enable the expiry mutant and delay timer delivery
so a reply reaches the authority at the lease boundary:

```sh
uv run hexfare sim --drivers 8 --riders 10 --seconds 3 --mutation expired_accept \
  --offer-delay-ms 3000 --timer-delay-ms 1 --failure-dir artifacts/synthetic-failures
```

This command intentionally exits 1 and prints a failure bundle path. Use that path with `replay`
and `minimize` above. The serving runtime cannot enable mutations. Ordinary `sim` and `sweep`
failures automatically retain their synthetic recipe; arbitrary recorded tapes without a recipe
remain replayable but cannot be minimized.

Diagnostic traces spool after 1 MiB and stop before the 64 MiB budget. Checksums, bundle writes and
failure replay stream JSONL. Reducer workers exchange trace files and bounded metadata, keeping
only the current candidate and best evidence rather than full traces for every trial. A normal
byte-budget stop has a replayable terminal observation; an oversized record or storage error leaves
explicitly incomplete evidence, rejected by replay and minimization. Successful v1 export and
legacy viewer exports still materialize in memory. See the [diagnostic plan](docs/plans/failure-artifacts-and-minimization.md)
for resource limits, reduction units and remaining work.

This is not yet the larger mutation corpus described in the research plan. `compare`
uses paired synthetic arrivals and includes batching delay in request-to-pickup wait.

## Run a research study

```sh
uv run hexfare research --seeds 2 --out artifacts/study
uv run hexfare view artifacts/study
```

This runs greedy and batch matching with fixed price and an explicit surge-response model. Each
arm runs in a supervised process with a deadline, writes a checksummed run bundle and replays it.
The inspector compares outcomes and lets you select an arm, seek through pickup/occupied movement,
inspect a driver and toggle H3 cells. JSON/CSV reports include all potential demand, conditional wait
quantiles, paired differences and assumptions. Price response is a sensitivity model, not calibrated
economics. `--policies greedy` runs without the matching extra.

For a historical window, fetch from the official NYC coordinate-bearing 2015 archive:

```sh
uv run hexfare fetch-tlc --start 2015-01-23T18:00:00 --seconds 600 --limit 200 \
  --out data/cache/yellow.csv
uv run hexfare import-tlc data/cache/yellow.csv --start 2015-01-23T18:00:00 \
  --seconds 600 --limit 200 --out data/cache/yellow.json
uv run hexfare historical data/cache/yellow.json --drivers 12 --out artifacts/historical
uv run hexfare replay artifacts/historical
uv run hexfare research --dataset data/cache/yellow.json --drivers 12 --seeds 2 \
  --out artifacts/historical-study
uv run hexfare view artifacts/historical-study
```

The fetch is an ordered, bounded prefix and may omit most of the window. Its receipt records that
selection, URL and source checksum. Import records filtering counts and rejects invalid coordinates,
durations, extreme speeds and ambiguous local timestamps. Modern zone-only files are rejected;
zone IDs are not fabricated into precise coordinates. Pickup time is a demand-time proxy, not an
observed request time. See the official [TLC catalog](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
and [field dictionary](https://www.nyc.gov/assets/tlc/downloads/pdf/data_dictionary_trip_records_yellow.pdf).

`examples/trips.csv` is a hand-authored fixture for an offline walkthrough, not observed taxi data.
Use it with `import-tlc` and `--seconds 120`. Successful research bundles stream the trace separately
from at most 120 sampled viewer frames. New output directories are required to preserve evidence.
For the complete protocol, artifact layout and interpretation rules, read [RESEARCH.md](docs/RESEARCH.md).

## Route on roads

```sh
uv run hexfare import-roads examples/roads.osm --out data/cache/roads.json
uv run hexfare sim --road-graph data/cache/roads.json --drivers 3 --riders 8 --seconds 30 \
  --bundle --out artifacts/road-run
uv run hexfare replay artifacts/road-run
uv run hexfare view artifacts/road-run
```

Matching costs and movement use the same frozen directed graph. The model includes segment snaps,
one-way detours, supported turns and explicit speed/signal/turn assumptions. Unavailable routes
remain unavailable. `historical` and `research` accept the same road options; `calibrate-travel`
fits a graph-bound slowdown profile using separate training and held-out trips. The supplied road
fixtures are hand-authored. See [ROUTING.md](docs/ROUTING.md) for real OSM import/fetch, attribution,
calibration commands and coverage limits. These are frozen research travel-time models, not live traffic.

## Exercise real sockets

Start a clean server, then run the bounded generator in another terminal:

```sh
uv run hexfare serve
uv run hexfare bench --drivers 100 --rate 10 --seconds 10
```

The smoke result retains every intended rider operation, scheduled/actual attempt timestamps,
terminal outcomes, generator lag and commitment fraction. It explicitly excludes pickup occupancy
and uses eight-second synthetic trips. It is a functional measurement baseline, **not a capacity
benchmark**: no 10K-driver, 500-matches/s or stable tail-latency claim has been established.
Use a fresh server for each independent smoke run so prior assignments do not alter supply.
The inspector HTTP port also exposes `/metrics` in Prometheus format, including ingress wait and
transition-time histograms, queue depth and slow-consumer disconnects.

## Small core, explicit promises

- H3 resolution-9 buckets discover candidates; exact distance filtering determines eligibility.
- A hold expires; an accepted assignment does not. Pings cannot release trips.
- Sessions and location sequences fence old commands. Request retries preserve assignment identity.
- Greedy and bounded SciPy batch proposals share one reservation path.
- One asyncio consumer serializes transitions; bounded writers isolate slow clients.

The index starts with a conservative occupied-cell scan, and travel time uses a haversine/speed
proxy. Historical occupied duration is retained while straight-line positions interpolate between
pickup and drop-off. Idle drivers wait at their last destination. Surge experiments expose their
behavioural assumptions. Time-varying traffic, richer fault models, large-scale calibration, distributed
ownership and durable recovery remain separate extensions.

Generated traces/results live in ignored `artifacts/`. Existing `docs/research/` records prior
research, including assumptions superseded by the implementation design. Dependencies and
influences are listed in [NOTICE](NOTICE). [Contributing](CONTRIBUTING.md) · MIT license.
## Phase 2 measurements

Phase 3 recovery work has started. A local single-authority durability smoke can use
`hexfare serve --ledger-path artifacts/shard.sqlite3 --shard-id s0`; restart with the
same path and ID to replay committed ingress. It supports greedy distance dispatch.
See the [Phase 3 distributed plan](docs/plans/phase-3-distributed.md) for the remaining
cross-shard and handoff gates.

The local research cluster can be started with
`hexfare cluster-serve --ledger-path artifacts/cluster.sqlite3 --shards s0 s1`.
It uses separate durable shard processes and a loopback gateway, with global retry,
acknowledged effect delivery, worker supervision and fenced process handoff. See the
[Phase 3 audit](docs/plans/phase-3-completion-audit.md) for guarantees, evidence and
the limits of the single-machine research implementation. Replay the 100-seed fault
campaign with `hexfare cluster-replay results/phase3/faults.json`.

The [measurement ledger](docs/plans/phase-2-measurements.md) and checked-in
[results](results/phase2/capacity/pooled.json) contain the road coverage evaluation, eight-process
10K-driver benchmark, matching comparison, synthetic event sensitivity and spatial index study.
Valid fixed-source 30-second endpoint replications give a pooled service-target bracket of
**5–25 requests/s with 10K drivers at 1 Hz**: p99 is 26.0 ms at 5/s and 117.0 ms at 25/s.
Individual runs vary; the ledger retains the misses and invalid generators. These short,
shared-host measurements use explicit warmup freezing and establish no sustained production SLA.

Install `--extra research` for `hexfare phase2-experiments`; use `hexfare bench-multi --help`
for synchronized live measurements. The runtime remains a single ephemeral authority.

```sh
uv sync --extra serve --extra matching --extra research --extra uvloop
.venv/bin/hexfare bench-multi --manage-server --url ws://127.0.0.1:8787 \
  --http-port 8788 --drivers 10000 --rates 5 10 25 50 --seconds 30 \
  --event-loop uvloop --freeze-warmup --spin-us 1500 --out artifacts/capacity-new
.venv/bin/hexfare bench-report artifacts/capacity-new --out artifacts/capacity-export
```
