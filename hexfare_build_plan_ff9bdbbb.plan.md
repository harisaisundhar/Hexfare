---
name: Hexfare build plan
overview: "Finish Hexfare in three phases on top of the completed research. Phase 1 builds the replayable city: a sans-IO core with sharding, the deterministic simulator, invariants and planted bugs. Phase 2 builds the real city and its numbers: asyncio shard servers, an open-loop 10K-driver benchmark, three experiments and the live map. Phase 3 ships it: docs, release gates, the clean v0.1.0 commit, the LinkedIn draft and the demo script."
todos:
  - id: p1-bootstrap
    content: "Phase 1: git init (personal identity, dev branch), uv package, deps, ruff, LICENSE; write SPEC/PLAN, run plan-critic, fix findings"
    status: pending
  - id: p1-core
    content: "Phase 1: sans-IO core (events, index, greedy matcher, surge, reserve, shard.step) with unit, Hypothesis stateful and purity tests"
    status: pending
  - id: p1-sharding
    content: "Phase 1: HRW res-7 shard map, res-9 halo rings, cross-shard reserve with lease and epochs, handoff/redirect, batched SolveBatch"
    status: pending
  - id: p1-sim
    content: "Phase 1: simulator (heap world, actors, TLC/Poisson riders, faults, swarm, BUGGIFY, liveness), invariants, trace hash, replay, ddmin"
    status: pending
  - id: p1-bugs
    content: "Phase 1: planted bugs B01-B10, hexfare bugs -> results/bugs.json; sweep 1000 seeds with 0 violations"
    status: pending
  - id: p2-server
    content: "Phase 2 revised scope: single-authority asyncio/uvloop WebSocket host, bounded writers, latency/GPS/GC telemetry and live feed; peers deferred"
    status: completed
  - id: p2-load
    content: "Phase 2: eight-process open-loop 10K-driver benchmark, raw evidence, plotted SLO-capacity brackets, fixed replications and explicit invalid controls"
    status: completed
  - id: p2-exp
    content: "Phase 2: historical greedy/batch experiment, explicitly synthetic MSG-location surge/radius sensitivity, H3/geohash/R-tree recall and cost reports"
    status: completed
  - id: p2-web
    content: "Phase 2 revised scope: local SVG/H3 inspector, road context, live observer and replay modes; no external tiles required"
    status: completed
  - id: p3-docs
    content: "Phase 3 revised scope: distributed authority design, placement/peer protocol, recovery evidence and docs"
    status: completed
  - id: p3-release
    content: "Phase 3 revised scope: two-process cross-shard ride, fenced handoff/recovery, fault tests and release gates"
    status: completed
  - id: p3-loom
    content: "Historical release/demo/social tasks: defer until distributed Phase 3 safety gates pass"
    status: pending
isProject: false
---

# Hexfare: build plan (Phases 1-3)

## Phase 3 scope update — 30 November 2026

The requested Phase 3 is now distributed shards, authority handoff and recovery.
The working implementation and explicit remaining safety gates are tracked in
[Phase 3 distributed plan](docs/plans/phase-3-distributed.md). The historical
release-only Phase 3 below is retained as original context; it is no longer the
completion criterion. Current code has stable identity ownership and a fenced,
durable single-authority recovery slice. The subsequent completed implementation adds
cross-shard dispatch, global retry, durable effects, worker recovery and handoff; see
the [Phase 3 completion audit](docs/plans/phase-3-completion-audit.md) and results/phase3.

## Current implementation status — 29 November 2026

Phase 2 is complete for the subsequently selected **single-authority research laboratory**.
The authoritative scope and measurement ledger is
[Phase 2 measurements](docs/plans/phase-2-measurements.md); evidence is under
[results/phase2/capacity](results/phase2/capacity/pooled.json).

The measured service-target crossing is bracketed at 5–25 requests/s in pooled valid fixed-source
30-second endpoint replications with 10K drivers at 1 Hz. A separate exploratory sweep observed
10 requests/s passing and 25 failing. All individual misses and invalid generators are retained;
per-run tail variability and an invalid 60-second control prevent a sustained-capacity claim.
The benchmark uses the declared optional uvloop/warmup-freeze protocol, not default serving GC.

The historical design below records the original distributed proposal. Sharding, peer handoff,
the larger planted-bug/property-testing campaign and durable recovery are future scope rather
than capabilities of this laboratory. The original two-shard Phase 2 gate was replaced by the
single-authority live registration/GPS/commit/observer test. Phase 3 release work remains pending.

Research is done: [docs/research/2026-11-28-technical-hexfare.md](docs/research/2026-11-28-technical-hexfare.md). Approving this plan is the single design checkpoint. After approval: write a condensed `.context/SPEC.md` and `.context/PLAN.md` from it, run `plan-critic` and fix its findings, then build without stopping. The only stops are a RECONSIDER verdict or something git can't undo.

## Decisions (research-backed; one change from the prompt)

- **H3:** drivers at res 9, surge at res 8.
- **Shard key changed to res 7.** Only 4 res-6 cells cover the Manhattan box, so at 4 shards HRW leaves one shard empty (max/mean load 2.43). At res 7 there are 30 cells and max/mean is 1.19, measured just now. Ownership is HRW (blake2b over `cell7:shard`), cached, with a versioned map.
- **Topology:** 4 shard processes, one uvloop event loop each. Smart clients read `shardmap.json` and connect straight to the owning shard. Shard-to-shard traffic uses persistent peer WebSockets. No gateway, no broker, no Docker.
- **Halo, defined in res-9 rings rather than res-6 cells.** Each shard receives remote drivers in the res-9 cells within k_max = 6 rings of its border, so a 2 km search near an edge sees every candidate. Halo entries carry `as_of` and are dropped after 2 s.
- **Writes:** reserve-at-owner with a lease. TTL 3 s on the owner's clock only, an idempotent `reservation_id`, and epoch fencing.
- **Handoff:** after 3 consecutive pings in a foreign cell, epoch+1. The old owner sends `Handoff` and tells the driver `Redirect`; the driver reconnects. Handoff is deferred while the driver holds a lease.
- **Matching:**
  - Greedy is the default: expand `grid_disk` k = 0..6, filter by haversine, pick the lowest ETA (distance over 8 m/s), tie-break on `driver_id`.
  - Batched: a 1.5 s window, scipy `linear_sum_assignment` in a thread pool (verified to release the GIL).
- **Surge:**
  - Per res-8 cell, every 1 s: EWMA (alpha 0.2) of demand and idle supply.
  - z = (D+1)/(S+1), smoothed by averaging over `grid_disk(k=1)`.
  - Multiplier m = 1 + beta·max(0, z − 1.1). Hysteresis switches on at 1.2 and off at 1.0; cap 3.0; m moves at most 0.25 per tick.
- **IDs and cells are ints** (the `h3.api.basic_int` API). Set iteration is then independent of `PYTHONHASHSEED`, which keeps the core deterministic by construction.
- **Drivers own their state.** Every ping carries `status` (idle / offered / busy) and `trip_id`. A restarted shard rebuilds from pings and refuses to grant reserves for one lease TTL (a fencing wait).

```mermaid
flowchart LR
  subgraph hosts [Two hosts, one core]
    SimHost["sim/world.py: virtual clock, faults, BUGGIFY"]
    AsyncHost["server/shard.py: uvloop + websockets"]
  end
  Runtime["runtime.run_effects: same dispatch order"]
  Core["core.Shard.step(event, now_ms) to effects"]
  SimHost --> Runtime
  AsyncHost --> Runtime
  Runtime --> Core
  Core --> Index["index: res-9 cells to driver ids"]
  Core --> Matcher["matcher: greedy and batch"]
  Core --> Surge["surge: res-8 EWMA"]
  Core --> Reserve["reserve: leases, epochs"]
  Core --> ShardMap["shardmap: HRW on res-7"]
```

## Repo layout (`~/Hexfare`)

- `pyproject.toml`, `uv.lock` (Python `>=3.15,<3.16`), `.gitignore` (`.context/`, `.venv/`, `data/cache/`, `traces/`).
- [src/hexfare/core/](src/hexfare/core/):
  - `events.py`: msgspec Structs. Events: `DriverPing`, `RideRequest`, `OfferReply`, `Tick`, `PeerMsg`, `BatchSolved`, `Restarted`. Effects: `SendClient`, `SendPeer`, `SetTimer`, `SolveBatch`, `Trace`.
  - `index.py`, `matcher.py`, `batch.py`, `surge.py`, `reserve.py`, `shardmap.py`, `halo.py`, `geo.py` (haversine, ETA), `config.py` (all knobs, a `chaos` callable, a `bug` id).
  - `shard.py`: `class Shard: def step(self, ev, now_ms) -> list[Effect]`.
- `src/hexfare/runtime.py`: a `Host` protocol (`send_client`, `send_peer`, `set_timer`, `solve_batch`) and `run_effects(effects, host)`.
- `src/hexfare/sim/`: `world.py`, `actors.py` (drivers, riders, trips, repositioning), `faults.py`, `swarm.py`, `buggify.py`, `invariants.py`, `trace.py`, `minimize.py`, `bugs.py`, `scenario.py` (TLC window, stadium spike).
- `src/hexfare/server/`: `shard.py`, `peer.py`, `frames.py` (msgpack codec), `metrics.py` (Prometheus + hdrhistogram), `feed.py` (live-map feed).
- `src/hexfare/load/`: `driver.py`, `rider.py`, `worker.py`, `schedule.py`.
- `src/hexfare/data/tlc.py`: a pinned SoQL query against `2yzn-sicd`, a checksum, a cache in `data/cache/`, and a filter for (0,0) and out-of-box points.
- `src/hexfare/cli.py`: argparse commands `serve | sim | sweep | replay | minimize | bugs | bench | exp | demo`.
- `bench/`: `run_bench.py`, `exp_matching.py`, `exp_surge.py`, `exp_index.py`, `plot.py`. Output goes to `results/*.json` and `results/*.png`.
- `web/`: `index.html`, `app.js`, using pinned CDN builds (h3-js 4.5.0, deck.gl 9.4.2, MapLibre 5.6.2) and OpenFreeMap Positron.
- `tests/` (minimal) and `docs/DESIGN.md`.

## Phase 1: the replayable city (spec, core, sharding, simulator)

Goal: everything that decides correctness is pure and proven in the simulator before any socket exists.

1. **Bootstrap.**
   - `git init`, `git config user.name Harisai`, `git config user.email harisaisundhar@gmail.com`, branch `dev`.
   - `uv init --package` with the deps:
     - runtime: h3, msgspec, websockets, uvloop, numpy, scipy, prometheus-client, hdrhistogram
     - dev: pytest, hypothesis, ruff, matplotlib, pygeohash, rtree
   - Ruff config; MIT LICENSE. Write SPEC/PLAN, run plan-critic, fix.
2. **Core, single shard, TDD.**
   - `index.py`: move a driver only when its cell changes.
   - `matcher.py` (greedy), `surge.py`, `reserve.py`.
   - `shard.py`, which wires them and emits `SendClient(Offer)`.
   - Tests:
     - unit tests per module;
     - a Hypothesis `RuleBasedStateMachine` (ping, request, accept, decline, tick) checking the invariants after every step;
     - `test_core_purity.py`, an AST scan that bans `time`, `random`, `asyncio` and `socket` in `core/`.
3. **Sharding in the core.**
   - `shardmap.py`: HRW, plus a property test that adding a shard moves only about 1/S of the cells.
   - `halo.py`: static border-ring precompute and `HaloUpdate` every 500 ms.
   - Cross-shard `ReserveReq/Ack/Nack/Release`, and `Handoff/Redirect` with epochs.
   - Batched mode: `SolveBatch` effect in, `BatchSolved` event back.
4. **Simulator** (a port of SeedKV `sim/`).
   - Heap ordered by `(at_ms, seq)`; RNG streams from `blake2b(seed, purpose)`; STORM cap.
   - Actors:
     - 4 shards running `core.Shard`;
     - drivers on a Manhattan random walk that reposition toward higher surge;
     - riders from the TLC window, or Poisson, with logistic elasticity on price and ETA;
     - a trip lifecycle.
   - Faults, chosen by a swarm mask per seed: GPS drop, GPS jitter, message delay, loss and duplication, partition, shard kill and restart, clock skew. A liveness phase at the end heals everything.
   - BUGGIFY is injected into the core through `config.chaos`.
5. **Invariants** in `sim/invariants.py`, checked after every event:
   - `NO_DOUBLE_BOOK`
   - `NO_DOUBLE_MATCH`
   - `RADIUS` (on the shard's view, within the staleness bound)
   - `SURGE_BOUND`
   - `SURGE_SMOOTH`
   - `LIVE`, checked at the end: every request ends matched or answered `NoDriver`.
6. **Replay and corpus.**
   - `trace.py`: SHA-256 over the msgpack encoding of every effect, plus an optional JSONL snapshot every second for the map.
   - `hexfare sim --seed N` and `replay schedule.json`; `minimize.py` runs ddmin over fault tokens.
   - `bugs.py` holds B01-B10 (research notes `dst.md`), each guarded by `if cfg.bug == "B0x"` and recording its expected invariant. `hexfare bugs` writes `results/bugs.json` and needs 3-of-3 replays with the same invariant.
   - `test_sim_determinism.py`: the same seed twice gives the same hash.

**Phase 1 exit:**

- `uv run pytest` and ruff pass.
- `hexfare sweep --seeds 1000 --jobs 12` finds 0 violations.
- 10/10 planted bugs are caught, each with a minimized schedule.
- First numbers: match rate and pickup ETA on the TLC window in the simulator.

## Phase 2: the real city and its numbers

1. **Shard server** (`server/shard.py`).
   - `uvloop.run`; `websockets.asyncio.server.serve(compression=None, ping_interval=None)`.
   - Decode a msgspec frame, call `core.step`, then `run_effects` with an asyncio host:
     - timers use `loop.call_at`;
     - `SolveBatch` goes to `run_in_executor` on a thread pool;
     - peers connect from the lower shard id to the higher.
   - `gc.freeze()` after warmup. Prometheus on port 9200+i. `/feed` sends per-cell aggregates once a second.
2. **Server-side latency, measured in the host, not the core.** Stamp `perf_counter_ns` when a `RideRequest` frame is decoded and record when the `Offer` frame's `send()` returns. Record GPS ingest (frame read to index applied) as a second histogram. Histograms are dumped as hdrhistogram V2 strings on SIGTERM.
3. **Load generator** (`load/`).
   - 8 spawned worker processes, each running uvloop. `resource.setrlimit` raises the file limit with no sudo, and connections ramp at 500/s to stay under `somaxconn`.
   - **Drivers:** 10K persistent sockets, each to its owning shard. The intended send time is `epoch + k*1s + phase(d)`; pings are acked so the client side gets a round-trip time.
   - **Riders:** a pool of persistent sockets sending requests open-loop at rate R from TLC points. Drivers accept offers automatically. Trips last 8 s in the benchmark, which keeps supply alive at high R; this is documented as a load-test simplification.
   - Client latency is `T_done − T_intended`. The run is invalid if the p99 schedule lag exceeds min(50 ms, 10% of the period).
4. **Benchmark** (`hexfare bench`).
   - Hold 10K drivers at 1 Hz. Step the rider rate through 25, 50, 100, 200, 300, 400, 500, 750, 1000 req/s and stop at the knee (rules in research notes `latency.md`).
   - `results/bench-*.json` records:
     - the schema, both latency definitions, p50/p99/p99.9, offers versus no-driver replies, and generator lag;
     - hardware (from sysctl), OS, Python and package versions, commit, process split.
   - One chart: the load curve.
   - The three old claims (10K drivers, p99 < 50 ms, 500 matches/s) are reported as measured, hit or miss.
5. **Experiments** (JSON + PNG each).
   - **Greedy vs batched:** match quality from the simulator on the TLC window (pickup ETA mean and p90, match rate); latency cost from a short real run.
   - **Surge during the MSG spike:** off vs on vs a radius cap, with the matcher fixed. Time series of idle drivers (slack), pickup ETA, completions per minute and unserved requests. This is the wild goose chase.
   - **Index:** H3 dict vs pygeohash buckets vs rtree. Update and query cost, plus recall against brute force at 1, 2 and 3 km.
6. **Live map.**
   - `web/app.js` with `?live=` (shard feeds) or `?replay=` (a sim JSONL file).
   - Layers: `H3HexagonLayer` for res-8 surge, shard-ownership res-7 cells that grey out when a shard dies, `ScatterplotLayer` for drivers, `ArcLayer` for matches.
   - `hexfare demo` starts 4 shards, light load, a key-triggered stadium spike, `--kill N`, and `http.server`.

**Phase 2 exit:**

- The benchmark JSON contains a valid knee.
- 3 experiment JSONs and charts are in `results/`.
- The map runs both live and from replay.
- A two-shard server smoke test passes in pytest.

## Phase 3: ship

1. **Docs:**
   - README: 60-second quick start, a headline numbers table with exact definitions and the command behind each, a GIF slot, known limits.
   - ACKNOWLEDGEMENTS.md: the 72-row borrow table plus dependency licences checked against `uv.lock`.
   - NOTICE: the TLC sentence and OSM/OpenFreeMap attribution. CHANGELOG, `docs/DESIGN.md`.
2. **Gates:**
   - pytest, `ruff check`, `ruff format --check`.
   - Sweep of 1000+ seeds with 0 violations; `hexfare bugs` 10/10.
   - Leak grep for `intuit`, corp hostnames, `/Users/hsv01` and secrets, across everything including `uv.lock` and `results/`.
   - Every README number traced to a JSON file.
3. **Release.** An orphan `main` holding one commit, `v0.1.0`, with the personal identity, tagged. `dev` stays local. You get the commands `git remote add origin git@github.com:harisaisundhar/Hexfare.git` and `git push -u origin main --tags`.
4. **Loom:**
   - Update the Hexfare entry in `~/Loom/Brain/09-Resume/linkedin.md` from measured numbers and the definition.
   - Write the 10-minute demo script in `.context/DEMO-SCRIPT.md` (private): live map, stadium spike with smooth surge, kill a shard, replay a planted double-booking seed, show the fix.
   - Close the ledger and suggest `/work-sync`.

## Working rules

- TDD with minimal tests. Ruff clean. Results before polish.
- Subagents only for small, bounded slices: `exp_index.py`, `web/app.js`, `plot.py`, the docs drafts.
- Commit on `dev` at each green step.

## Cut order if time runs short

Batched mode in the live server (keep it in the simulator), then the radius-cap arm, then the replay mode of the live map. Never cut: the determinism test, invariants, the bug corpus, open-loop measurement, or honest miss reporting. Stretch goals (3.15t, hot-cell split, OSRM, forecast) are out of v0.1.0.
