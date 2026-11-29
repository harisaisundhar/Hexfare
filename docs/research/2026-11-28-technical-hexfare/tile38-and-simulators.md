# Tile38, Moving-Object Stores, and Ride-Hailing Simulators

This axis compares [Tile38](https://github.com/tidwall/tile38) — the closest mature open-source analogue to a real-time moving-object index with geofencing and pub/sub — against academic and industry ride-hailing simulators, and maps lessons onto Hexfare’s sans-IO Python matching core (H3-sharded, event-in/effect-out). Repository inspection used shallow upstream clones; cited paths refer to those trees unless noted.

## Tile38 as a Moving-Object Index

Tile38 presents itself as an in-memory geolocation data store with spatial search, realtime geofencing, leader/follower replication, and AOF persistence ([Tile38 README](https://github.com/tidwall/tile38/blob/master/README.md), commit `3b354aee078573746d3049f2b63d43abb879d0e0`, accessed 2026-11-28, confidence: High, tier: Primary). That positioning is structurally different from Hexfare: Tile38 is a network-facing server (RESP/HTTP/WebSockets) with wall-clock hooks and external I/O, whereas Hexfare deliberately keeps matching, surge, and leases in pure Python with effects emitted to asyncio shards or a deterministic simulator.

### Dual indexing inside each collection

Each Tile38 collection maintains four parallel structures: an ID-sorted `btree.Map` for object lookup, an `rtree.RTreeGN` spatial index for geometry, a value-sorted btree for non-spatial string objects, and an expiry btree for TTL objects (`internal/collection/collection.go`, Tile38 `3b354aee`). On `Set`, a prior object is removed from the spatial tree before the replacement is inserted (`indexDelete` / `indexInsert` in the same file), so a GPS update is always delete-plus-insert on the R-tree leaf for that ID, not an in-place coordinate patch. Hexfare’s `core/index.py` H3 bucketing is coarser but shard-local; Tile38’s R-tree stays metric-accurate at object granularity globally per collection.

The spatial tree is Josh Baker’s generic R-tree ([tidwall/rtree](https://github.com/tidwall/rtree), commit `b4eb0a4ed2f1e821ba9732f550d3099e65d425bd`, MIT), not a separate “btree geospatial” structure. B-trees in Tile38 index hooks, hook spatial candidates, groups, and object metadata (`internal/server/server.go`).

### How NEARBY and kNN ordering work

`NEARBY` without an explicit meter radius performs k-nearest-neighbor traversal: `Collection.Nearby` builds a geodetic distance function from the query center using the Schubert–Zimek–Kriegel minimum-distance formulation for R-tree rectangles (`internal/collection/geodesic.go`, citing DOI 10.1007/978-3-642-40235-7_9) and calls `spatial.Nearby` with that metric (`internal/collection/collection.go`). The underlying `RTreeGN.Nearby` uses a best-first priority queue ordered by distance (`rtree.go` in tidwall/rtree, lines 711–761), so candidates are discovered in ascending distance until the scan writer hits `LIMIT` (`internal/server/scanner.go`, default cap 100 when unset).

When a radius is supplied (`nearby fleet point lat lon 6000`), `cmdNearby` treats the search area as a circle and stops the iterator once geodetic distance exceeds the circle’s meters (`internal/server/search.go`, `cmdNearby`). That unifies radius search and kNN in one command path. `SPARSE` switches to quadtree-style bounding-box subdivision for INTERSECTS-style filtering and cannot combine with unlimited kNN (`search.go` error “cannot use SPARSE without a point distance”). `WITHIN` and `INTERSECTS` use `geoSearch`: R-tree rectangle search, then sort hits by object ID for stable iteration — not distance order (`collection.go`, `geoSearch`).

For Hexfare’s greedy matcher (`core/matcher.py`) and H3 index, the lesson is algorithmic, not structural: maintain a spatial index where kNN is best-first with a geodetic or cell-distance bound, and apply hard radius cutoffs in the iterator before scoring. Hexfare can approximate Tile38’s kNN ordering within a cell and its ring neighbors without porting the R-tree.

### Static geofences: enter, exit, cross, inside, outside

Static fences attach to `NEARBY`, `WITHIN`, or `INTERSECTS` queries with a `FENCE` keyword. On each mutating command, Tile38 builds `commandDetails` (old object, new object, key, timestamp) and compares fence geometry against old and new positions (`internal/server/fence.go`, `fenceMatch`). Detection semantics are documented in the README: `enter`, `exit`, `inside`, `outside`, and `cross` (movement segment intersecting the fence area) ([README geofencing section](https://github.com/tidwall/tile38/blob/master/README.md), accessed 2026-11-28, confidence: High, tier: Primary). `cross` uses a temporary line string between old and new centers and may temporarily switch a `within` fence to `intersects` for the segment test (`fence.go`).

Hook candidates are narrowed before per-hook work: hooks with “outside” detection live in `hooksOut`; crossing hooks sit in `hookCross`; all spatial hooks are indexed in `hookTree` and searched over the bounding union of old and new object rectangles (`internal/server/aof.go`, `getQueueCandidates`). Only hooks whose collection key matches the updated object are evaluated. This pattern — spatial index over *fence definitions* to avoid scanning every hook on every SET — is worth abstracting in Hexfare as “which surge cells or lease rules might this GPS tick affect?” in `core/surge.py` / `core/reserve.py`, keyed by H3 rather than lon/lat R-tree.

### Roaming geofences: object A near object B

Roaming fences answer “which other objects came within X meters when this object moved?” Official documentation describes `NEARBY people FENCE ROAM people * 5000` and optional `NODWELL` to suppress repeated “still nearby” events ([Tile38 roaming geofences](https://tile38.com/topics/roaming-geofences), accessed 2026-11-28, confidence: High, tier: Primary). Implementation on each `set` with roam enabled:

1. `fenceMatchNearbys` builds a geodesic bounding rectangle around the updated object, runs `col.Intersects` on that rect, then filters by true geodetic distance and ID glob (`internal/server/fence.go`, `fenceMatchNearbys`).
2. `fenceMatchRoam` diffs the “nearby” sets before and after the update; pairs that persist are “dwelling” and removed unless `NODWELL` (`fence.go`, `fenceMatchRoam`).

Emitted JSON uses `detect: "roam"`, with `nearby` or `faraway` sub-objects and meter distance (`tests/fence_roaming_test.go`). This set-diff primitive maps cleanly to Hexfare’s “rider entered match radius of driver D” as paired enter/exit effects in `core/events.py`, with optional dwell suppression mirroring `NODWELL` for 1 Hz GPS streams.

**Cost warning (Medium confidence):** In GitHub issue #163, maintainer tidwall noted that `NEARBY people FENCE ROAM people * 5000` performs a NEARBY-style query after every SET, broadcasting to all points in radius — costly at high point density ([issue #163](https://github.com/tidwall/tile38/issues/163), accessed 2026-11-28, confidence: Medium, tier: Established). Hexfare should not fire a global kNN on every driver tick; H3 cell-local candidate sets plus explicit diff against prior tick neighbors align better with the 10K×1 Hz hypothesis.

### Pub/sub, SETHOOK, SETCHAN, and fan-out

Three delivery paths exist: live connections (client holds `NEARBY ... FENCE`), pub/sub channels (`SETCHAN` / `SUBSCRIBE`), and webhooks (`SETHOOK` with HTTP/Kafka endpoints). After mutations, `queueHooks` evaluates candidate hooks, runs `FenceMatch`, publishes channel messages via `Publish`, and queues webhook JSON in buntdb with 30s TTL for asynchronous `Hook.manager` delivery (`internal/server/aof.go`, `queueHooks`; `internal/server/hooks.go`, `proc`).

`Publish` copies messages to all channel subscribers under read lock, pattern subscribers via `tidwall/match`, then enqueues replication to followers (`internal/server/pubsub.go`). Live geofence clients receive updates through `lstack` batched to `liveBuffer` consumers (`internal/server/live.go`). Fan-out is O(subscribers) per message with no cross-shard routing — fine for a single region, unlike Hexfare’s `core/shardmap.py` and `server/peer.py`.

Hexfare can adopt the *semantics* — hook metadata, detect filters, JSON envelope with command/time/id — in `server/frames.py` (msgspec) and `sim/trace.py`, without webhook HTTP workers or buntdb queues.

### Replication and AOF

Mutable commands append to an in-memory AOF buffer; `loadAOF` replays on startup (`internal/server/aof.go`). Leader-only geofence hook execution is gated by `followHost() == ""` in the mutation path (`aof.go`, fence block). Followers consume replication streams (`internal/server/follow.go`, metrics `tile38_replication_info`). Hexfare’s deterministic simulator (`sim/world.py`, `sim/swarm.py`) already offers stronger correctness replay than AOF; production shards would need explicit event sourcing, not Tile38-style log shipping, for the sans-IO core.

## Published Tile38 performance figures and methodology

The authoritative bundled benchmark is `tile38-benchmark`: default 50 parallel clients, 100,000 requests per test, optional pipelining, tests including `NEARBY-KNN` limits 1/10/100 and radii 1/10/100 km (`cmd/tile38-benchmark/main.go`, Tile38 `3b354aee`). Preparation typically loads a bench collection before timed phases (see benchmark subcommands in the same file).

Independent published numbers are sparse and dated. A 2018 gist on 8 GB RAM / 4 vCPU reports roughly 85,271 ops/s for `NEARBY` within 1 km, 67,384 ops/s for 10 km, and 14,798 ops/s for 100 km, with sub-10 ms latencies for most requests at 1 km ([harshasoftware gist](https://gist.github.com/harshasoftware/798a91fb894bb79d41e1610420778701), accessed 2026-11-28, confidence: Medium, tier: Low). The Go project’s `sweet` benchmark harness reports p50/p90/p99 latency and ops/s for NEARBY (`golang/benchmarks`, [sweet/benchmarks/tile38/main.go](https://github.com/golang/benchmarks/blob/master/sweet/benchmarks/tile38/main.go), accessed 2026-11-28, confidence: Medium, tier: Established).

**No sources found for** Tile38 NEARBY or roaming-geofence benchmarks at 10,000 moving points updated at 1 Hz with p99 latency under 50 ms on 2024–2026 hardware. Extrapolating 2018 single-host ops/s to Hexfare’s sharded Python core would be Low confidence. Hexfare should measure in `bench/` with `sim/swarm.py` and publish methodology alongside `server/metrics.py`.

Sources disagree on production scale: README and docs position Tile38 as production-ready, while the maintainer in issue #163 states a single instance cannot match Uber-scale traffic and roaming fences amplify SET cost. Using the conservative view for capacity planning is appropriate.

## Uber and adjacent open geospatial pieces

Uber’s [H3](https://github.com/uber/h3) (Apache-2.0) is the hexagonal index Uber uses for supply/demand and dispatch analysis ([Uber H3 blog](https://www.uber.com/us/en/blog/h3/), accessed 2026-11-28, confidence: High, tier: Primary). Hexfare already centers H3 in `core/index.py` — closer to Uber’s production spatial aggregation model than to Tile38’s per-object R-tree. [kepler.gl](https://www.uber.com/us/en/blog/keplergl/) is visualization-only (deck.gl/React); it helps debug `web/` and trace replay but does not inform matching latency.

No open-source Uber dispatch/matching service was found; H3 and visualization tools complement but do not replace Tile38-style proximity engines for Hexfare’s matcher design.

## Ride-hailing and fleet simulators

### COMSET (GISCUP)

COMSET is an event-driven Java simulator: priority queue of timed events, TLC trip records as resources, agents on an OSM-derived map, and a pluggable `FleetManager` (2020 GISCUP) ([steve-tjiang/GISCUP-2020](https://github.com/steve-tjiang/GISCUP-2020), commit `739d1132f5888e20521ed05335fbb3f51b183010`, accessed 2026-11-28). End-of-run metrics include average agent search time, average resource wait time, expiration percentage, cruise vs approach time (`README` in same repo). The 2019 variant used nearest-agent assignment with maximum lifetime ([JeroenSchols/COMSET-GISCUP](https://github.com/JeroenSchols/COMSET-GISCUP), accessed 2026-11-28, confidence: High, tier: Established). License file states MIT (`license.txt` in clone).

### MOVI / fleet-sim

MOVI (INFOCOM 2018) introduces a policy-agnostic fleet simulator over NYC TLC data with modular dispatch plug-in ([arXiv:1804.04758](https://arxiv.org/abs/1804.04758), accessed 2026-11-28, confidence: High, tier: Primary). The maintained fork `hitsuji5/fleet-sim` (MIT, commit `1673cb0ee8ddba98d17ab4ea18a05907bfa796bc`) preprocesses TLC CSVs into trip DBs, builds spatio-temporal demand profiles (`src/preprocessing/create_profile.py`: day-of-week × hour × grid cell counts), and precomputes OSRM travel times for fast replay.

### Other references (lighter weight for Hexfare)

| Project | Relevance |
| --- | --- |
| [MATSim maas / Taxi DVRP](https://github.com/matsim-org/matsim-maas) | Microscopic traffic + online taxi dispatch optimizers; heavy JVM/XML; useful algorithm references (nearest-empty vs scheduling under load) ([Maciejewski et al., IEEE IS 2016](https://github.com/matsim-org/matsim-maas/blob/master/README.md), accessed 2026-11-28, confidence: Medium, tier: Established). |
| [SUMO taxi / TraCI](https://sumo.dlr.de/docs/Simulation/Taxi.html) | Network-constrained DRT with configurable dispatch period (default 60s) and `traci` mode delegating assignment to an external process — analogous to Hexfare’s split between sim world and sans-IO core (Eclipse SUMO docs, accessed 2026-11-28, confidence: Medium, tier: Primary). |
| [Vehicles-Dispatch-Simulator](https://github.com/szlhl1040/Simulator) | Time-sliced order generation, cluster idle tables, DiDi orders; MIT; oriented to RL training (README, accessed 2026-11-28, confidence: Medium, tier: Established). |
| [ride-austin/server](https://github.com/ride-austin/server) | Full production-style rideshare stack (Java/Spring, Redis, MySQL); MIT, commit `24354717624c25b5d4faf0b7ea540e2742e8039f`; architecture patterns (state machine, surge areas) not a reusable sim (accessed 2026-11-28, confidence: Medium, tier: Established). |
| Didi KDD Cup 2017 repos | **No sources found for** an official open ride-hailing *simulator* under that cup; located repos are traffic prediction/MAPE solutions ([floydwch/kddcup2017](https://github.com/floydwch/kddcup2017), accessed 2026-11-28). |

Dynamic RideSharing-Pooling-Simulator (DRSP-Sim) and CoRide GitHub repos exist for pooled matching research but were not cloned; treat as optional extensions beyond Hexfare’s unshared greedy MVP.

## What Hexfare should borrow

**From Tile38**

- Roaming proximity as **set difference** on each move: compute neighbor set at t−1 and t, emit `nearby`/`faraway` (or Hexfare equivalents) only on membership change; optional dwell suppression (`NODWELL` semantics) for 1 Hz drivers (`fenceMatchRoam` pattern → `core/events.py`, `core/matcher.py`).
- Static fence **detect** vocabulary (`enter`/`exit`/`cross`/`inside`/`outside`) for cell-level surge boundaries and shard handoff (`core/surge.py`, `core/shardmap.py`).
- **Hook candidate filtering** by spatial overlap of mutation bounds against registered rules, not full-table scans (`getQueueCandidates` → `core/index.py` H3 ring refinement).
- **Effect envelope** shape: command, detect, key/id, timestamp, optional distance meters — align with `server/frames.py` and `sim/trace.py` for replay parity.

**From simulators**

- COMSET-style **evaluation metrics** wired into `sim/invariants.py` and `bench/`: mean wait, expiration rate, search/cruise time (`Simulator.java` / COMSET README).
- MOVI/fleet-sim **demand profiles** from TLC: dow×hour×spatial bins in `data/tlc.py`, consumed by `sim/world.py` for stochastic demand (`create_profile.py`).
- MOVI’s **policy-agnostic simulator boundary**: dispatch is swappable; environment responses identical across policies (`arxiv` §V → `sim/world.py` vs `core/matcher.py`).
- SUMO’s **external dispatch loop** (TraCI): periodic batch of reservations + fleet state fed to external matcher — mirrors Hexfare server tick batching (`core/batch.py`, `server/shard.py`).

## What Hexfare should not borrow

- Embedding Tile38 or RESP/Redis protocol as the matching engine (conflicts with sans-IO MIT core and Python 3.15 purity).
- Global R-tree per shard as the primary index when H3 already defines shard and surge geometry (`core/index.py` is the deliberate choice).
- Roaming fence **naïve** “full NEARBY after every SET” at 10K×1 Hz (maintainer cost warning).
- Leader/follower Tile38 replication as the scaling story; use regional sharding (`core/shardmap.py`, `server/peer.py`) instead.
- JVM-heavy COMSET/MATSim runtimes inside the hot path; mine metrics and event-driven patterns only.
- RideAustin’s monolithic Redis/MySQL stack for matching logic.

## Per-source reference table

| Source | What it does | Idea worth borrowing | Licence (verified) | Where in Hexfare |
| --- | --- | --- | --- | --- |
| [tidwall/tile38](https://github.com/tidwall/tile38) `@3b354aee` | In-memory geo DB; NEARBY/WITHIN/INTERSECTS; geofencing; pub/sub; AOF | Roaming set-diff; detect types; hook spatial filtering; kNN iterator pattern | MIT (`LICENSE` in clone) | `core/events.py`, `core/matcher.py`, `core/index.py`, `server/frames.py`, `sim/trace.py` |
| [tidwall/rtree](https://github.com/tidwall/rtree) `@b4eb0a4` | Generic R-tree; best-first Nearby | Distance-ordered kNN queue concept (not necessarily this library) | MIT (`LICENSE` in clone) | `core/matcher.py` (algorithm reference) |
| [Tile38 roaming docs](https://tile38.com/topics/roaming-geofences) | User-facing roam/NODWELL semantics | Product semantics for rider–driver proximity alerts | Documentation | `core/events.py`, `docs/DESIGN.md` |
| [tile38-benchmark](https://github.com/tidwall/tile38/blob/master/cmd/tile38-benchmark/main.go) | Standardized NEARBY/load tests | Benchmark matrix for `bench/` (clients, limit, radius) | MIT (same repo) | `bench/`, `server/metrics.py` |
| [Benchmark gist 2018](https://gist.github.com/harshasoftware/798a91fb894bb79d41e1610420778701) | Historical NEARBY ops/s | Sanity-check order of magnitude only (dated hardware) | N/A (gist) | `bench/` (comparison baseline, Low confidence) |
| [steve-tjiang/GISCUP-2020](https://github.com/steve-tjiang/GISCUP-2020) `@739d1132` | Event-driven TLC sim; FleetManager API | Priority-queue event loop; wait/search/expiration metrics | MIT (`license.txt` in clone) | `sim/world.py`, `sim/invariants.py`, `bench/` |
| [hitsuji5/fleet-sim](https://github.com/hitsuji5/fleet-sim) `@1673cb0e` | MOVI NYC sim; OSRM; demand profiles | TLC→spatio-temporal demand table; train/eval split | MIT (`LICENSE.txt` in clone) | `data/tlc.py`, `sim/world.py`, `load/` |
| [MOVI paper](https://arxiv.org/abs/1804.04758) | DQN dispatch vs RHC on 15M trips | Policy-agnostic sim architecture | arXiv nonexclusive license | `sim/world.py`, `core/matcher.py` |
| [uber/h3](https://github.com/uber/h3) | Hex hierarchical spatial index | Validates Hexfare’s H3-first design vs R-tree points | Apache-2.0 (per GitHub) | `core/index.py`, `core/surge.py` |
| [matsim-maas README](https://github.com/matsim-org/matsim-maas) | Taxi/DRT in MATSim | Nearest-empty vs scheduling under load | Repository docs (check module licences if vendored) | `core/matcher.py` (greedy baseline) |
| [SUMO Taxi docs](https://sumo.dlr.de/docs/Simulation/Taxi.html) | Network DRT + TraCI dispatch hook | External dispatch period; reservation batching | EPL-2.0 (SUMO project) | `core/batch.py`, `sim/world.py` |
| [ride-austin/server](https://github.com/ride-austin/server) `@24354717` | Full rideshare backend | Surge area / ride state machine ideas only | MIT (`LICENSE` in clone) | `core/reserve.py`, `web/` (patterns only) |
| [szlhl1040/Simulator](https://github.com/szlhl1040/Simulator) | City-scale RL taxi sim | Time-slice matching; cluster idle vehicle tables | MIT (per GitHub API) | `sim/swarm.py`, `core/surge.py` |

## Recommendations for Hexfare

1. Implement **roaming proximity** in the sans-IO core as neighbor-set diff per entity update with optional dwell suppression, using H3 k-ring or cell-local distance checks rather than global kNN on every tick (`core/events.py`, `core/index.py`, `core/matcher.py`).
2. Adopt Tile38-style **detect** labels and trace envelopes in msgspec frames so shard server and simulator share one replay vocabulary (`server/frames.py`, `sim/trace.py`, `sim/invariants.py`).
3. Port COMSET/fleet-sim **metrics and demand profiling** from TLC into `data/tlc.py` and assert them in `bench/` alongside the p99 &lt; 50 ms hypothesis for `core/batch.py` on 10K drivers at 1 Hz.
4. Keep matching **shard-local**: treat Tile38’s single-collection R-tree as a reference for correctness of distance ordering within a cell, not as a cross-region data model (`core/shardmap.py`).
5. Use `sim/faults.py` / `sim/buggify.py` to inject dropped hook equivalents (missed enter events) and verify lease safety in `core/reserve.py`.

## Risks

1. **Roaming-at-scale cost:** Tile38’s per-SET neighbor query pattern does not scale linearly to dense fleets; Hexfare’s 10K×1 Hz target may fail if implemented as unconstrained kNN per update (Medium confidence, from issue #163 + roam implementation).
2. **Benchmark gap:** No modern, roam-aware, write-heavy Tile38 numbers exist; performance claims remain hypothesis until Hexfare’s own `bench/` reproduces load with open methodology (High confidence on gap).
3. **Semantic mismatch:** Tile38 roaming is symmetric within a collection; ride-hailing matching is asymmetric (riders vs drivers, leases, surge). Blind copying of `ROAM` commands without role separation risks incorrect double-counting in `core/matcher.py`.
4. **License mix:** SUMO (EPL-2.0) and H3 (Apache-2.0) are not MIT; do not embed their code in the MIT core without compliance review; use ideas and external tooling only.
5. **Simulator overfit:** NYC-centric TLC profiles (`fleet-sim`) may not generalize to other `load/` regions without re-binning (`create_profile.py` assumptions).

## Conflicts and Gaps

**Conflicts noted:** Tile38 is described as production-ready in official docs, while the maintainer cautions that Uber-scale write rates and roaming fences require many distributed instances and careful radius tuning ([issue #163](https://github.com/tidwall/tile38/issues/163)). Historical gist benchmarks show very high NEARBY ops/s on empty-to-moderate collections; those figures do not account for roaming SET amplification or 2026 hardware — treat as optimistic for write-heavy match workloads.

**Gaps:** No verified open **Didi KDD Cup** ride dispatch simulator; no 2024–2026 Tile38 roaming benchmark; no direct measurement tying H3-sharded Python matching to Tile38-class latencies; DRSP-Sim and CoRide not primary-sourced in this pass. **No sources found for** RideAustin open dispatch source modules isolated from the full Java monorepo without further code archaeology.

> Conflicts noted: production-scale claims vs maintainer guidance; dated NEARBY benchmarks vs roaming SET cost. Gaps: missing modern roam benchmarks; no Didi KDD dispatch sim; asymmetric ride-hailing semantics vs symmetric Tile38 ROAM.