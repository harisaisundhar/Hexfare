# Hexfare

**A city you can replay.** One dispatch core runs in a virtual-time simulator and a real WebSocket
server. Follow a request from offer to commitment, inject failures, and verify the exact recorded
execution.

Status: **0.1.0 alpha**. This is an ephemeral synthetic laboratory. Restarting the authority starts a
fresh world; active trips are not recovered. See [design](docs/DESIGN.md) and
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
Source changes require regenerating bundles or checking out the original code for exact replay.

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
viewer frames still materialize in memory. See the [diagnostic plan](docs/plans/failure-artifacts-and-minimization.md)
for resource limits, reduction units and remaining work.

This is not yet the larger mutation corpus described in the research plan. `compare`
uses paired synthetic arrivals and includes batching delay in request-to-pickup wait.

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

## Small core, explicit promises

- H3 resolution-9 buckets discover candidates; exact distance filtering determines eligibility.
- A hold expires; an accepted assignment does not. Pings cannot release trips.
- Sessions and location sequences fence old commands. Request retries preserve assignment identity.
- Greedy and bounded SciPy batch proposals share one reservation path.
- One asyncio consumer serializes transitions; bounded writers isolate slow clients.

The index starts with a conservative occupied-cell scan, and travel time uses a haversine/speed
proxy. Surge is an isolated controller primitive, not yet an evaluated pricing model. Historical
data adapters, richer fault models, distributed ownership and durable recovery remain
explicit next increments.

Generated traces/results live in ignored `artifacts/`. Existing `docs/research/` records prior
research, including assumptions superseded by the implementation design. Dependencies and
influences are listed in [NOTICE](NOTICE). [Contributing](CONTRIBUTING.md) · MIT license.
