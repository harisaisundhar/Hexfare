---
topic: "Hexfare: real-time ride matching on H3, a city you can replay"
type: "technical"
goals: "Find the ideas worth borrowing (with licences) for a pure-Python, sans-IO ride-matching core driven by an asyncio WebSocket shard server and a deterministic simulator; settle H3 resolutions, sharding, matching, surge and an honest latency contract; find the riskiest assumptions."
date: "2026-11-28"
methodology: "Deep mode. Ten parallel research axes; each agent read source code (shallow clones) and primary docs, not only READMEs. Citations inline; confidence High / Medium / Low; source tiers Primary / Established / Low. Per-axis notes in 2026-11-28-technical-hexfare/. Coordinator re-verified load-bearing claims: H3 res 9/8/6 geometry, scipy GIL release, uvloop cp315/cp315t universal2 wheels, TLC Socrata window count, hdrhistogram 3.15 wheel gap, profiling.sampling on 3.15.2, CDN HTTP 200 pins, askew-dst absent from PyPI."
---

# Research Report: Hexfare

> **Type:** technical | **Date:** 2026-11-28 | **Constraints:** pure Python 3.15 (free-threaded 3.15t as a stretch experiment), MIT, open-source dependencies only, one Apple M3 Max laptop for benchmarks.
>
> **Assumptions:** the old claims (10K moving drivers, p99 under 50 ms, 500 matches/s) are hypotheses to measure, not targets to tune toward. Ideas are borrowed; code is copied only where the licence allows it and its header is kept.

---

## Executive summary

Hexfare can ship Phase 1 as a sans-IO matching core shared by an asyncio WebSocket shard server and a SeedKV-style deterministic simulator, indexing drivers on **H3 resolution 9** (~201 m edge, ~0.105 km² mean area), aggregating surge at **resolution 8** (~531 m, ~0.737 km²), and partitioning ownership at **resolution 6** (~3.725 km, ~36.1 km²) with **rendezvous hashing** on the res-6 cell id; pickup search should expand with **`grid_disk` at k = 3 / 6 / 8** for roughly 1 / 2 / 3 km radii (37 / 127 / 217 cells at a Manhattan sample) followed by mandatory haversine pruning ([geo-index](2026-11-28-technical-hexfare/geo-index.md)). Industry posts confirm **seconds-scale batching** and cellular surge, not sub-50 ms dispatch SLA folklore ([industry](2026-11-28-technical-hexfare/industry.md)); Castillo–Weyl and Banerjee–Johari justify EWMA-smoothed surge with hysteresis while warning that dispatch-radius limits confound surge A/B tests ([papers](2026-11-28-technical-hexfare/papers.md)). **scipy `linear_sum_assignment`** releases the GIL during Crouse's shortest-augmenting-path solve (~25–30 ms at n = 1000 on the bench laptop), so a **thread executor off the event loop** suffices for 1.5–2 s batches ([papers](2026-11-28-technical-hexfare/papers.md)). The **50 ms contract** must publish **server service latency** (request frame read → offer frame queued for write) and **client open-loop latency** (T_done − T_intended on a fixed schedule), with HdrHistogram merges and a custom multiprocess loader—not k6/Artillery—for 10K drivers at 1 Hz plus stepped rider rates until the load-curve knee ([latency](2026-11-28-technical-hexfare/latency.md)). The Python fast path (uvloop, websockets with `compression=None`, msgspec MessagePack, `gc.freeze()` after warmup) costs ~0.83 µs per synthetic GPS message on the M3 Max, so tails will come from I/O, matching unions, GC, and co-located load—not from H3 or decode alone ([python-fast-path](2026-11-28-technical-hexfare/python-fast-path.md)). TLC replay should use **NYC Open Data `2yzn-sicd`** (`pickup_datetime`, lat/lng)—not CloudFront parquet alone—with **109,791** Manhattan bbox pickups on Friday **2015-01-23 18:00–22:00** reproduced by the coordinator ([tlc-data](2026-11-28-technical-hexfare/tlc-data.md)). The live map is **pinned CDN UMD**: h3-js 4.5.0, deck.gl 9.4.2, MapLibre GL 5.6.2, OpenFreeMap Positron (all HTTP 200 on 2026-11-28) ([visualisation](2026-11-28-technical-hexfare/visualisation.md)). Cross-shard reads use **res-6 halo ghosts**; writes use **reserve-at-owner with short leases** and epoch-gated handoff at borders ([sharding](2026-11-28-technical-hexfare/sharding.md)). Determinism ports the author's Go simulator: heap-ordered virtual time, swarm masks, BUGGIFY, liveness phase, trace hash, ddmin on fault tokens—**not** PyPI loop-replacement DST libs as the core host ([dst](2026-11-28-technical-hexfare/dst.md)).

---

## Geospatial indexing

H3's resolution ladder matches Uber's published cell statistics: at res 9 / 8 / 6, average edges are **201 m / 531 m / 3.725 m** and average areas **~0.105 / 0.737 / 36.1 km²** (coordinator-verified with h3 4.5.1 on Python 3.15.2) [uber/h3 restable](https://github.com/uber/h3/blob/0313582/website/docs/library/restable.md) (accessed 2026-11-28, confidence: High, tier: Primary). Near NYC, `grid_disk` at k = 3 / 6 / 8 returns **37 / 127 / 217** res-9 cells covering roughly 1 / 2 / 3 km; pickup search must use the full disk (not `grid_ring` alone) then haversine-filter because res-9 area varies up to ~2× [uber/h3 algos.c](https://github.com/uber/h3/blob/0313582/src/h3lib/lib/algos.c) (accessed 2026-11-28, confidence: High, tier: Primary). No pentagons affect NYC (`is_pentagon` false; nearest res-9 pentagon ~2,000 km away). Microbenchmarks on the bench machine: `latlng_to_cell` ~0.47 µs; `grid_disk` ~2–15 µs for k = 1–5.

The recommended index is an inverted bucket map: `last_cell` per driver, `dict[cell, set[driver]]`, skipping updates when the cell is unchanged—most 1 Hz ticks at res 9. Compared to Redis GEO (geohash-scored ZSET plus box scan) [redis/geo.c](https://github.com/redis/redis/blob/15d1944/src/geo.c) (accessed 2026-11-28, confidence: High, tier: Primary), Tile38's per-object R-tree delete-insert [tidwall/tile38](https://github.com/tidwall/tile38) (see [tile38-and-simulators](2026-11-28-technical-hexfare/tile38-and-simulators.md)), and local rtree ~489 µs delete+insert at 10k points, H3 buckets stay O(1) for typical moves. **pygeohash** (MIT) is suitable for bench comparison; **geohash2** is AGPL and must not ship in the MIT core.

Full axis: [geo-index.md](2026-11-28-technical-hexfare/geo-index.md).

---

## Sharding, membership, and cross-shard coordination

**Rendezvous (HRW) hashing** on the res-6 parent cell id gives minimal remap when shard count changes at O(shards) lookup cost—acceptable at tens to low hundreds of shards if the owner is cached per cell until the shard-map version changes [Thaler & Ravishankar, CSE-TR-316-96](https://www.eecs.umich.edu/techreports/cse/96/CSE-TR-316-96.pdf) (accessed 2026-11-28, confidence: High, tier: Primary). Uber's Ringpop used consistent hashing rings with virtual replicas [Ringpop architecture docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) (accessed 2026-11-28, confidence: High, tier: Primary); jump consistent hash [arxiv:1406.2294](https://arxiv.org/pdf/1406.2294) (accessed 2026-11-28, confidence: High, tier: Primary) fits numeric shard indices if HRW CPU becomes hot.

**Topology:** smart clients read a versioned shard map from `core/shardmap.py`, open one WebSocket to the owning shard (one hop on the 1 Hz GPS path). `server/peer.py` pushes halo driver summaries and carries owner-directed `ReserveDriver` RPCs (second hop only for cross-shard matches). Brokers (NATS/ZeroMQ) stay off the hot path [ZeroMQ brokerless whitepaper](https://wiki.zeromq.org/whitepapers:brokerless) (accessed 2026-11-28, confidence: High, tier: Established). **SWIM/memberlist gossip** is deferred for v0.1 while the shard map is static; Ringpop's checksum-and-reroute pattern remains reference material for future elasticity [hashicorp/memberlist](https://github.com/hashicorp/memberlist) (accessed 2026-11-28, confidence: High, tier: Primary).

**Handoff** at res-6 borders is not spelled out in published Uber materials (InfoQ narrative only). Synthesis: epoch-gated prepare/commit/drain with border dwell hysteresis; reserves name `driver_id` + `epoch` to fence duplicate writers. **Halo:** start with the **1-ring** of res-6 neighbors; widen to **2-ring** when pickup radius exceeds ~1.3× res-6 edge (~5 km). Ghost entries carry `as_of` metadata; stale ghosts rank below fresh locals [PETSc vec manual](https://petsc.org/release/manual/vec/) (accessed 2026-11-28, confidence: High, tier: Primary). **Reserve-at-owner:** Gray–Cheriton leases and Shapiro reservation protocols justify short TTL holds on the driver owner's shard before commit [Gray & Cheriton leases](http://i.stanford.edu/pub/cstr/reports/cs/tr/90/1298/CS-TR-90-1298.pdf) (accessed 2026-11-28, confidence: High, tier: Primary).

Full axis: [sharding.md](2026-11-28-technical-hexfare/sharding.md).

---

## Matching, surge, and assignment (papers)

Castillo, Knoepfle, and Weyl ([EC'17 / Management Science 2025](https://doi.org/10.1287/mnsc.2022.00096), accessed 2026-11-28, confidence: High, tier: Primary) show greedy dispatch at low prices can collapse idle supply ("wild goose chase") and that surge rationing shifts the market off that branch. Banerjee, Riquelme, and Johari ([EC'15](http://www.columbia.edu/~ww2040/8100F16/Riquelme-Johari-Banerjee.pdf), accessed 2026-11-28, confidence: High, tier: Primary) argue threshold dynamic pricing buys robustness under misspecified demand rather than beating optimal static throughput—Hexfare should report surge experiments against that honest framing. Recommended surge mechanics: EWMA demand/supply → raw imbalance z → **k-ring smoothed** z̃ (k ∈ {1,2}) → multiplier m = 1 + β·max(0, z̃ − z_dead) with **hysteresis** (on ~1.2, off ~1.0), **per-tick rate cap** ~0.5, **ceiling** 3×; rider demand via logistic **D(T,p)** plus reservation-price abandonment; optional **additive** driver bonuses per Garg & Nazerzadeh ([arXiv:1905.07544](https://arxiv.org/pdf/1905.07544), accessed 2026-11-28, confidence: High, tier: Primary). Driver repositioning when neighboring cell surge exceeds home by **δ ≈ 0.15–0.3** after idle **t_min**.

**Matching:** greedy expanding **`grid_disk` by ETA** for baseline; batched **1.5–2 s** windows with **`scipy.optimize.linear_sum_assignment`** on negated pickup ETA costs. SciPy's solve uses **Crouse shortest augmenting path** in `rectangular_lsap.cpp`, releases the **GIL** during solve (coordinator: four concurrent 1000×1000 solves **28 ms** vs one at **29 ms**); ~**25–30 ms** for one 1000×1000 square solve on the bench laptop [scipy `04feaa6b`](https://github.com/scipy/scipy) (accessed 2026-11-28, confidence: High, tier: Primary). Li et al. ([arXiv:2504.02346](https://arxiv.org/abs/2504.02346), accessed 2026-11-28, confidence: High, tier: Primary) show **dispatch-radius caps** also cure WGC—surge-only A/B must hold the matcher fixed.

Full axis: [papers.md](2026-11-28-technical-hexfare/papers.md).

---

## Industry engineering (Uber, Lyft, DoorDash, Grab)

Uber documents **H3** for surge and dispatch analysis with **1-minute** hex aggregates and **kRing smoothing** up to ring 20 in streaming pipelines [Uber streaming pipelines blog](https://www.uber.com/us/en/blog/building-scalable-streaming-pipelines/) (accessed 2026-11-28, confidence: High, tier: Primary); historical DISCO used **S2 level-12** (~3.31 km²) shard keys and **~4 s** driver pings in secondary 2015 accounts [High Scalability DISCO](https://highscalability.com/how-uber-scales-their-real-time-market-platform/) (accessed 2026-11-28, confidence: Medium, tier: Established). Product copy describes matching in **"a few seconds"** after request, not greedy nearest-driver [Uber Marketplace Matching](https://www.uber.com/us/en/marketplace/matching/) (accessed 2026-11-28, confidence: High, tier: Primary). Lyft's 2025 dispatch primer formalizes **weighted bipartite matching every few seconds** [eng.lyft.com dispatch](https://eng.lyft.com/solving-dispatch-in-a-ridesharing-problem-space-821d9606c3ff) (accessed 2026-11-28, confidence: High, tier: Primary). DoorDash runs regional **MIP dispatch multiple times per minute** [DoorDash MIP dispatch](https://careersatdoordash.com/blog/next-generation-optimization-for-dasher-dispatch-at-doordash/) (accessed 2026-11-28, confidence: High, tier: Primary). Grab documents **geohash-level** supply/demand ratios and patent literature on **surge oscillation** when multipliers hover near 1.0. **No primary source** publishes end-to-end **dispatch p99** at 10K-driver scale; DeepETA documents **few-ms** model inference only [Uber DeepETA](https://www.uber.com/us/en/blog/deepeta-how-uber-predicts-arrival-times/) (accessed 2026-11-28, confidence: High, tier: Primary). **p99 < 50 ms** is Hexfare's contract to define and measure.

Full axis: [industry.md](2026-11-28-technical-hexfare/industry.md).

---

## Tile38, simulators, and evaluation metrics

Tile38 maintains btree + R-tree per collection; each `SET` is spatial delete-insert; **`NEARBY`** uses best-first kNN on geodesic distance [tidwall/tile38](https://github.com/tidwall/tile38) (accessed 2026-11-28, confidence: High, tier: Primary). **Roaming fences** diff neighbor sets before/after each move—cheap vocabulary for rider–driver enter/exit with optional **NODWELL**—but the maintainer warns full **NEARBY after every SET** does not scale to dense fleets [Tile38 issue #163](https://github.com/tidwall/tile38/issues/163) (accessed 2026-11-28, confidence: Medium, tier: Established). Hexfare should use **H3-local neighbor-set diff**, not global kNN per tick. **No sources** for Tile38 benchmarks at **10K points × 1 Hz** with p99 < 50 ms on 2024–2026 hardware.

COMSET (GISCUP 2020) contributes **wait, search, expiration** metrics on TLC replay [steve-tjiang/GISCUP-2020](https://github.com/steve-tjiang/GISCUP-2020) (accessed 2026-11-28, confidence: High, tier: Established). **fleet-sim** (MOVI) contributes **day-of-week × hour × cell** demand profiles from TLC [hitsuji5/fleet-sim](https://github.com/hitsuji5/fleet-sim) (accessed 2026-11-28, confidence: High, tier: Primary). Uber's open geo stack is **H3 + kepler.gl**, not an open matcher.

Full axis: [tile38-and-simulators.md](2026-11-28-technical-hexfare/tile38-and-simulators.md).

---

## Honest latency and load generation

**Coordinated omission** makes closed-loop generators lie about tails [Gil Tene QCon 2015](https://qconsf.com/sf2015/system/files/presentation-slides/hownottomeasurelatency_nov2015_qconsf.pdf) (accessed 2026-11-28, confidence: High, tier: Primary). **wrk2** records latency from **intended** operation start times [wrk2 README](https://github.com/giltene/wrk2/blob/master/README.md) (accessed 2026-11-28, confidence: High, tier: Primary)—Hexfare's client metric should follow that rule, **not** mix `record_corrected_value` on the same histogram [HdrHistogram](https://github.com/HdrHistogram/HdrHistogram) (accessed 2026-11-28, confidence: High, tier: Primary).

**Server service latency:** complete request frame read → offer frame fully queued for write. **Client open-loop latency:** T_done − T_intended with T_intended fixed at run start. Use **`hdrhistogram` 0.10.8** as `HdrHistogram(1, 60_000_000, 3)`; merge V2 encodings across loader processes. PyPI ships **no cp315 wheel** (sdist builds locally); on **3.15t**, **pyhdrh re-enables the GIL** on import—in-repo fallback remains an option.

Custom **multiprocess loader** in `load/`: 10K persistent WebSockets, 1 Hz driver schedule, stepped rider Poisson/grid rate; invalidate runs when schedule-lag p99 > min(50 ms, 10% of period). **Knee:** highest rider rate still valid under SLO before error blow-up or generator invalidation [ScyllaDB benchmarking](https://www.scylladb.com/2021/03/04/best-practices-for-benchmarking-scylla/) (accessed 2026-11-28, confidence: Medium, tier: Established). macOS: raise `ulimit -n`; optional `kern.ipc.somaxconn` via sudo; **10K** loopback connections fit **~16K** ephemeral ports if persistent.

Full axis: [latency.md](2026-11-28-technical-hexfare/latency.md).

---

## Python fast path and profiling

Default stack: **CPython 3.15.2 GIL-on**, **`uvloop.run()`**, **`websockets.asyncio.server.serve(..., compression=None)`**, shared **msgspec** MessagePack structs (`gc=False` where acyclic). Consider **`ping_interval=None`** at ~10K peers to avoid ~500 protocol pings/s (default 20 s interval). **`gc.freeze()`** after warmup; Python **3.15 reverted incremental GC**—tune as generational, not 3.14 incremental advice [Python 3.15 whatsnew](https://docs.python.org/3/whatsnew/3.15.html#gc) (accessed 2026-11-28, confidence: High, tier: Primary). Optional **`asyncio.eager_task_factory`**.

Measured M3 Max pipeline (decode + `latlng_to_cell` res 9 + dict update + encode): **~0.83 µs/msg** (~1.21M msg/s)—**~8.3 ms/s** CPU at 10K msg/s before matching and I/O [python-fast-path](2026-11-28-technical-hexfare/python-fast-path.md). Profiling: **`python -m profiling.sampling {run,attach,dump,replay}`** on 3.15.2 (coordinator-verified, PEP 799); **py-spy 0.4.4**, **memray 1.21.0**, **`python -m asyncio ps|pstree`**. **uvloop 0.23.0** ships **cp315 and cp315t macOS universal2** wheels covering arm64 (coordinator-verified—not a build risk).

**3.15t stretch:** imports succeed for core deps but free-threading remains experimental (PEP 779); **hdrhistogram** re-enables GIL—prefer **process-per-shard** on 3.15 for production.

Full axis: [python-fast-path.md](2026-11-28-technical-hexfare/python-fast-path.md).

---

## NYC TLC trip data

Yellow taxis carried lat/lng through **June 2016**; **July 2016+** official files use zone IDs [TLC user guide](https://www.nyc.gov/assets/tlc/downloads/pdf/trip_record_user_guide.pdf) (accessed 2026-11-28, confidence: High, tier: Primary). **Today's CloudFront parquet** is zone-only even for 2015 months (`yellow_tripdata_2015-01.parquet` verified 175,325,767 B) [DuckDB NYC Taxi blog](https://duckdb.org/2024/10/16/driving-csv-performance-benchmarking-duckdb-with-the-nyc-taxi-dataset) (accessed 2026-11-28, confidence: High, tier: Established). Working coordinate path: NYC Open Data **`2yzn-sicd`** with column **`pickup_datetime`** (not `tpep_pickup_datetime`). Coordinator-reproduced count: **Friday 2015-01-23 18:00–22:00**, Manhattan bbox **40.70–40.88°N, -74.02–-73.93°W → 109,791 pickups**; peak **590 pickups/min at 19:20**; MSG/Penn zone **186** post-game **1,057 pickups 21:30–22:30** (peak **28/min at 22:12**). Knicks vs Magic at MSG **2015-01-23 19:30** anchors stadium spike [Basketball-Reference schedule](https://www.basketball-reference.com/teams/NYK/2015_games.html) (accessed 2026-11-28, confidence: High, tier: Established).

Licence: metadata **licenseId null**—treat as **NYC Open Data Terms of Use + TLC attribution**, not confirmed CC0. Ship **fetch script + pinned SoQL + checksum**, not full months; NOTICE sentence per axis note.

Full axis: [tlc-data.md](2026-11-28-technical-hexfare/tlc-data.md).

---

## Live map visualisation

Static **`web/index.html`**: load in order **h3-js 4.5.0** (Apache-2.0), **deck.gl 9.4.2** `dist.min.js` (MIT), **MapLibre GL 5.6.2** UMD (BSD-3-Clause)—**do not pin MapLibre 6.x** (no UMD). **`deck.DeckGL` + `mapStyle`** (not ESM-only MapLibreOverlay). Basemap: **OpenFreeMap Positron** `https://tiles.openfreemap.org/styles/positron` (no key); attribution OpenStreetMap / OpenMapTiles / OpenFreeMap. Layers: **`H3HexagonLayer`** (supply/demand/surge on v4 index strings), **`ScatterplotLayer`** (~10K drivers with `updateTriggers`), **`ArcLayer`** (matches). Offline: self-hosted **Protomaps PMTiles** or `map: false`. Pinned CDN URLs returned **HTTP 200** on 2026-11-28 (coordinator-verified). **kepler.gl** deferred (React build chain).

Full axis: [visualisation.md](2026-11-28-technical-hexfare/visualisation.md).

---

## Deterministic simulation and planted bugs

Port SeedKV Go design: min-heap **(virtual_time, insertion_seq)**; purpose-split RNG streams; **BUGGIFY** (activate p=0.25, fire p=0.25) per [FoundationDB Buggify.h](https://github.com/apple/foundationdb/blob/master/flow/include/flow/Buggify.h) (accessed 2026-11-28, confidence: High, tier: Primary); **swarm mask** per seed; **STORM** caps; **TigerBeetle-style liveness phase**; **SHA-256 trace hash**; **ddmin** on fault-token schedule. Ride faults: GPS drop/jitter, message delay/loss/dup, shard kill, clock skew, heal. Core follows **h11/websockets sans-IO**: one **`run_effects()`** interpreter shared by `sim/world.py` and `server/shard.py`.

Python policy: ban `time`, `random`, `asyncio`, `socket` in `core/`; **`PYTHONHASHSEED=0`** in CI; sort string sets before iteration; same-seed same-hash self-test. PyPI **simloom 0.5.0**, **detloop**, **detangle** exist; **`askew-dst` does not exist on PyPI** (coordinator-verified)—reference only, not core host. Ten candidate planted bugs B01–B10 in axis note.

Full axis: [dst.md](2026-11-28-technical-hexfare/dst.md).

---

## Newest work (2024–2026)

| Year | Work | What is newest for Hexfare |
| --- | --- | --- |
| **2026** | Xu et al., Driver Surge Maps ([arXiv:2611.32001](https://arxiv.org/abs/2611.32001), accessed 2026-11-28, confidence: High, tier: Primary) | Joint **smooth bonus maps + matching LP**; formal spatial smoothness in driver incentives. |
| **2025** | Castillo et al., Management Science ([DOI 10.1287/mnsc.2022.00096](https://doi.org/10.1287/mnsc.2022.00096), accessed 2026-11-28, confidence: High, tier: Primary) | Journal **WGC vs surge vs matching** ranking—surge experiment framing. |
| **2025** | Uber RL marketplace balance ([Uber blog 2025](https://www.uber.com/us/en/blog/reinforcement-learning-for-modeling-marketplace-balance/), accessed 2026-11-28, confidence: High, tier: Primary) | **Value signal in ranker**; greedy local balance causes future surge elsewhere. |
| **2025** | Lyft dispatch primer ([Jul 2025](https://eng.lyft.com/solving-dispatch-in-a-ridesharing-problem-space-821d9606c3ff), accessed 2026-11-28, confidence: High, tier: Primary) | Explicit batch **every few seconds** trade-off narrative. |
| **2025** | Li et al. two-radius dispatch ([arXiv:2504.02346](https://arxiv.org/abs/2504.02346), accessed 2026-11-28, confidence: High, tier: Primary) | **Dispatch-radius cap** removes WGC without pricing alone. |
| **2025** | Xu & Yan two-sided spatial queues ([arXiv:2507.17983](https://arxiv.org/abs/2507.17983), accessed 2026-11-28, confidence: High, tier: Primary) | Joint **zigzag dispatch + dynamic price** MDP. |
| **2024** | Mulay et al. rider strategic behavior ([arXiv:2408.04272](https://arxiv.org/abs/2408.04272), accessed 2026-11-28, confidence: High, tier: Primary) | Riders **relocate out of surge**—complicates per-cell elasticity. |
| **2024** | D2SN end-to-end dispatch RL ([arXiv:2408.10479](https://arxiv.org/abs/2408.10479), accessed 2026-11-28, confidence: Medium, tier: Primary) | Single-stage learned dispatch vs heuristics at scale claims. |
| **2024–2026** | Python **profiling.sampling** (PEP 799, Python 3.15) | Stdlib **async-aware** flamegraphs for shard debugging. |
| **2024–2026** | PyPI **simloom 0.5.0** | Asyncio DST reference; **not** Hexfare core host. |
| **2024–12** | Antithesis Python SDK | Commercial hypervisor properties—out of scope for MIT laptop sim. |

Nothing in this window obviates Hexfare's minimal **H3 + greedy/batch LAP + EWMA surge + sans-IO DST**; the frontier is joint learning, repositioning, and production-scale streaming feature pipelines.

---

## Decision matrix

| Design choice | Options considered | Evidence | Verdict |
| --- | --- | --- | --- |
| Index structure | H3 res-9 buckets vs Redis GEO vs rtree vs geohash | H3 ~0.47 µs index + O(1) moves; rtree ~489 µs update [geo-index](2026-11-28-technical-hexfare/geo-index.md) | **H3 inverted index** in `core/index.py` |
| Shard hashing | HRW vs Ringpop ring vs jump hash vs static range | HRW minimal remap at S≲128; Uber used rings at scale [sharding](2026-11-28-technical-hexfare/sharding.md) | **HRW on res-6 cell id**; cache owner per cell |
| Topology | Smart client vs gateway forward vs broker | Brokers add hop [ZeroMQ brokerless](https://wiki.zeromq.org/whitepapers:brokerless); Ringpop one-hop forward | **Smart client → owner**; peer RPC for halo/reserve |
| Cross-shard protocol | Ghost halo + owner reserve vs 2PC vs duplicate indexes | PETSc halo; Gray leases [sharding](2026-11-28-technical-hexfare/sharding.md) | **Halo reads + reserve-at-owner**; 2PC deferred |
| Matcher (baseline) | Greedy grid_disk by ETA vs global kNN | Tile38 kNN costly at scale [issue #163](https://github.com/tidwall/tile38/issues/163); industry batches seconds | **Greedy k=6–8 disk + haversine** |
| Matcher (batch) | 1–2 s batch + LAP vs auction | DiDi ~2 s narrative [papers](2026-11-28-technical-hexfare/papers.md); Ashlagi batching theory | **1.5–2 s batch** default; shorten when scarce |
| Solver / executor | scipy LSA thread pool vs process pool vs LAPJV port | GIL released in C++ solve (coordinator 28 ms ×4) | **`ThreadPoolExecutor` + scipy** off loop |
| Surge model | EWMA + k-ring + hysteresis vs threshold tiers | Uber 1-min H3 windows + kRing; Castillo WGC [industry](2026-11-28-technical-hexfare/industry.md) | **EWMA z̃, β≈0.8, cap 3×, rate limit 0.5** |
| Histogram | hdrhistogram vs in-repo HDR | No cp315 wheel; 3.15t GIL on pyhdrh [latency](2026-11-28-technical-hexfare/latency.md) | **hdrhistogram 0.10.8** on 3.15; fallback if build fails |
| Server stack | uvloop+websockets vs stdlib asyncio | ~0.83 µs/msg synthetic; universal2 uvloop wheels | **3.15 GIL + uvloop + msgspec + compression=None** |
| Basemap | OpenFreeMap vs OSM raster vs CARTO/Stadia | OSM tile policy forbids heavy demo load [OSMF policy](https://operations.osmfoundation.org/policies/tiles/) | **OpenFreeMap Positron**; PMTiles offline |

---

## Recommended starting design for Phase 1

| Parameter | Value |
| --- | --- |
| Driver index resolution | **9** |
| Surge aggregation resolution | **8** (`cell_to_parent(driver, 8)`) |
| Shard key | **res-6 parent** + **HRW** shard map versioned JSON |
| Pickup expansion | **`grid_disk(k=6)`** default (~2 km) + haversine; k=3/8 for bench arms |
| Index | `dict[H3Cell, set[driver_id]]` + `last_cell` |
| Shard processes | **One asyncio process per shard** on **127.0.0.1**; static map v0.1 |
| Halo | **1-ring res-6** ghosts; `as_of_seq`; peer push **250–500 ms** (tune from RTT) |
| Reserve | Owner lease **TTL 2–5 s** (tune > peer p99); idempotent `reservation_id` |
| Handoff | **Epoch + 3-tick dwell** at res-6 border before migrate |
| Greedy matcher | ETA proxy (haversine stub until road ETA module) |
| Batch window | **1.5 s**; scipy LSA on negated ETA; **thread pool** |
| Surge tick | **1 s** EWMA α≈0.2; smooth **grid_disk(k=1)** at res 8; z_hi=1.2, z_lo=1.0; Δm≤0.5 |
| Stale driver purge | Drop/down-rank **>30 s** since last GPS |
| Latency | Dual histograms; loader **12** processes; rider ladder to knee |
| TLC window | **2015-01-23 18:00–22:00** bbox; filter (0,0) |
| Web map | CDN pins: h3-js **4.5.0**, deck.gl **9.4.2**, MapLibre **5.6.2**, Positron style |
| Sim | Heap world; seeds 1..1000 nightly; **BUGGIFY off** in liveness |

---

## Conflicts between sources

**Dynamic pricing efficacy:** Banerjee EC'15 (dynamic thresholds do not beat optimal static throughput) vs Castillo MS'25 (without rationing, WGC under greedy dispatch)—likely different objectives (steady-state throughput vs collapse avoidance). Hexfare should test WGC metrics separately from revenue/throughput [papers](2026-11-28-technical-hexfare/papers.md).

**WGC remedies:** Castillo ranks surge above matching tweaks; Li 2025 shows **two-radius dispatch** alone can remove bad equilibria—run three-way experiments (surge / radius / both) [papers](2026-11-28-technical-hexfare/papers.md).

**Shard hashing at Uber scale:** Lamping jump hash vs Ringpop rings vs Hexfare HRW—Uber operational rings vs academic HRW at small S; Hexfare keeps HRW until `bench/` shows dominance [sharding](2026-11-28-technical-hexfare/sharding.md).

**Spatial index history:** Uber 2015 DISCO secondary sources cite **S2**; 2018+ Uber posts standardize **H3**—migration over years; Hexfare uses H3 only [industry](2026-11-28-technical-hexfare/industry.md).

**TLC coordinate availability:** Open Data 2015 schema lists lat/lng; **CloudFront parquet republished ~2022 zone-only**—do not assume one URL family [tlc-data](2026-11-28-technical-hexfare/tlc-data.md).

**Tile38 scale claims:** README "production-ready" vs maintainer issue #163 on roaming SET cost—use conservative write-heavy planning [tile38-and-simulators](2026-11-28-technical-hexfare/tile38-and-simulators.md).

**Compression default:** websockets enables permessage-deflate; Hexfare msgpack path wants **`compression=None`** [python-fast-path](2026-11-28-technical-hexfare/python-fast-path.md).

**MapLibre packaging:** deck.gl standalone docs lag; **MapLibre 6.x lacks UMD**—pin **5.6.2** [visualisation](2026-11-28-technical-hexfare/visualisation.md).

**SciPy docstring:** names Jonker–Volgenant; code is **Crouse SAP**—cite correctly in DESIGN [papers](2026-11-28-technical-hexfare/papers.md).

**Unresolved:** Uber's exact **driver handoff wire protocol** at cell boundaries (no primary source). Published **k-ring + EWMA + hysteresis** numeric surge tuning (synthesis, Medium–Low confidence). **OpenFreeMap** SLA under stadium-scale concurrent viewers (not load-tested).

---

## Borrow table

| Idea | Source | Licence | Where in Hexfare |
| --- | --- | --- | --- |
| H3 res ladder, `grid_disk`/`grid_ring`, pentagon-safe fallbacks | [uber/h3](https://github.com/uber/h3) | Apache-2.0 | `core/index.py`, `core/shardmap.py`, `bench/` |
| Python H3 bindings (v4 string cells) | [uber/h3-py](https://github.com/uber/h3-py) | Apache-2.0 | `core/index.py`, `core/surge.py`, `web/` |
| Fast-then-safe `grid_disk` pattern | [HydroniumLabs/h3o](https://github.com/HydroniumLabs/h3o) | BSD-2-Clause | `bench/` reference only |
| Geohash ZSET + box scan baseline | [redis/redis geo.c](https://github.com/redis/redis/blob/15d1944/src/geo.c) | BSD-style headers | `bench/` geohash arm |
| R-tree delete+insert mover baseline | [Toblerity/rtree](https://github.com/Toblerity/rtree) | MIT | `bench/` |
| MIT geohash for experiments | [wdm0006/pygeohash](https://github.com/wdm0006/pygeohash) | MIT | `bench/` |
| HRW `max_s h(cell, shard)` placement | Thaler & Ravishankar CSE-TR-316-96 | paper | `core/shardmap.py` |
| Jump consistent hash for huge S | [arxiv:1406.2294](https://arxiv.org/pdf/1406.2294) | paper | `core/shardmap.py` fallback |
| Ringpop handle-or-forward, no double forward | [uber/ringpop-go](https://github.com/uber/ringpop-go) | MIT | `server/shard.py` optional proxy |
| Consistent hash ring + replicas | [uber/ringpop-node](https://github.com/uber/ringpop-node) | MIT | `core/shardmap.py` alt |
| SWIM checksum + reroute while map diverges | [Ringpop architecture docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) | blog (cite only) | `server/peer.py`, `sim/faults.py` |
| SWIM suspicion / Lifeguard timing ideas | [hashicorp/memberlist](https://github.com/hashicorp/memberlist) | MPL-2.0 | future membership |
| PETSc ghost/halo exchange pattern | [PETSc vec manual](https://petsc.org/release/manual/vec/) | docs | `server/peer.py`, `core/index.py` |
| Short TTL leases at authority | [Gray & Cheriton leases](http://i.stanford.edu/pub/cstr/reports/cs/tr/90/1298/CS-TR-90-1298.pdf) | paper | `core/reserve.py` |
| Reservation acquire → execute → release | [Shapiro escrow 2013](https://www.lip6.fr/Marc.Shapiro/papers/2013/escrow-DCC-2013.pdf) | paper | `core/reserve.py`, `core/matcher.py` |
| Product lease hold API shape | [Google Actions Center lease spec](https://developers.google.com/actions-center/reference/grpc-api-v2/lease-specification) | docs | `core/reserve.py` |
| Brokerless P2P on hot path | [ZeroMQ brokerless whitepaper](https://wiki.zeromq.org/whitepapers:brokerless) | whitepaper | client design |
| Wild goose chase + slack diagnostic | [Castillo et al. MS 2025](https://doi.org/10.1287/mnsc.2022.00096) | paper | `core/surge.py`, `sim/invariants.py`, `bench/` |
| Threshold dynamic pricing robustness | [Banerjee et al. EC'15](http://www.columbia.edu/~ww2040/8100F16/Riquelme-Johari-Banerjee.pdf) | paper | `core/surge.py` |
| Additive driver surge pay | [Garg & Nazerzadeh arXiv:1905.07544](https://arxiv.org/pdf/1905.07544) | paper | `sim/world.py` |
| Batch bipartite value + assignment | [Xu et al. KDD'18](https://doi.org/10.1145/3219819.3219824) | paper | `core/batch.py` |
| Myopic −distance batch baseline | [Tang et al. KDD'19](https://doi.org/10.1145/3292500.3330724) | paper | `bench/` |
| Batching competitive ratio / Patient policy | [Ashlagi et al. arXiv:1808.03526](https://arxiv.org/abs/1808.03526) | paper | `core/batch.py`, `core/matcher.py` |
| Two-radius dispatch vs WGC | [Li et al. arXiv:2504.02346](https://arxiv.org/abs/2504.02346) | paper | `core/matcher.py` |
| Spatial price spillover / k-ring smooth | [Lee et al. SSRN](https://cbw.sh/publications/lee_ssrn18.pdf) | paper | `core/surge.py` |
| Smooth driver bonus maps + LP | [Xu et al. arXiv:2611.32001](https://arxiv.org/abs/2611.32001) | paper | `core/surge.py` roadmap |
| LAP solver literacy | Kuhn / Munkres / Jonker–Volgenant / Bertsekas auction | paper | `core/batch.py` |
| Crouse SAP + GIL release in LSA | [scipy/scipy `04feaa6b`](https://github.com/scipy/scipy) | BSD | `core/batch.py` |
| Uber H3 surge + kRing streaming features | [Uber H3 blog](https://www.uber.com/en-US/blog/h3/) | blog (cite only) | `core/surge.py` |
| Uber DISCO cell filter → ETA rank | [High Scalability DISCO](https://highscalability.com/how-uber-scales-their-real-time-market-platform/) | blog (cite only) | `core/matcher.py` |
| Few-second batching product narrative | [Uber Marketplace Matching](https://www.uber.com/us/en/marketplace/matching/) | blog (cite only) | `core/batch.py` |
| RL value in ranker / future imbalance | [Uber RL balance blog 2025](https://www.uber.com/us/en/blog/reinforcement-learning-for-modeling-marketplace-balance/) | blog (cite only) | `core/matcher.py` hook |
| Lyft bipartite batch trade-offs | [Lyft dispatch Jul 2025](https://eng.lyft.com/solving-dispatch-in-a-ridesharing-problem-space-821d9606c3ff) | blog (cite only) | `docs/DESIGN.md` |
| Lyft wild-goose-chase edge weights | [arXiv:2310.13810](https://arxiv.org/abs/2310.13810) | paper | `core/batch.py` |
| DoorDash periodic regional re-solve | [DoorDash MIP dispatch](https://careersatdoordash.com/blog/next-generation-optimization-for-dasher-dispatch-at-doordash/) | blog (cite only) | `core/batch.py`, `server/shard.py` |
| Grab geohash SD ratio / oscillation patent | [Grab supply/demand 2019](https://engineering.grab.com/understanding-supply-demand-ride-hailing-data) | blog (cite only) | `core/surge.py` |
| Roaming proximity set-diff + NODWELL | [tidwall/tile38](https://github.com/tidwall/tile38) | MIT | `core/events.py`, `core/matcher.py` |
| Fence detect vocabulary enter/exit/cross | [Tile38 README geofencing](https://github.com/tidwall/tile38/blob/master/README.md) | MIT | `core/surge.py`, `sim/trace.py` |
| Hook spatial candidate filtering | tile38 `getQueueCandidates` pattern | MIT | `core/index.py` |
| Best-first kNN ordering concept | [tidwall/rtree](https://github.com/tidwall/rtree) | MIT | `core/matcher.py` |
| COMSET wait/search/expiration metrics | [steve-tjiang/GISCUP-2020](https://github.com/steve-tjiang/GISCUP-2020) | MIT | `sim/invariants.py`, `bench/` |
| TLC dow×hour×cell demand profiles | [hitsuji5/fleet-sim](https://github.com/hitsuji5/fleet-sim) | MIT | `data/tlc.py`, `sim/world.py` |
| Policy-agnostic sim boundary | [MOVI arXiv:1804.04758](https://arxiv.org/abs/1804.04758) | paper | `sim/world.py` vs `core/matcher.py` |
| SUMO external dispatch period | [SUMO Taxi docs](https://sumo.dlr.de/docs/Simulation/Taxi.html) | EPL-2.0 (tooling only) | `core/batch.py` |
| wrk2 intended-time latency schedule | [wrk2](https://github.com/giltene/wrk2) | Apache-2.0 | `load/`, `bench/` |
| HdrHistogram merge + 3 sig digits | [HdrHistogram_py](https://github.com/HdrHistogram/HdrHistogram_py) | Apache-2.0 | `server/metrics.py`, `bench/` |
| Open vs closed load models | [NSDI 2006 open vs closed](https://www.usenix.org/conference/nsdi-06/open-versus-closed-cautionary-tale) | paper | `docs/DESIGN.md` |
| CO definition + stall thought experiment | [Gil Tene QCon 2015 PDF](https://qconsf.com/sf2015/system/files/presentation-slides/hownottomeasurelatency_nov2015_qconsf.pdf) | slides | `docs/DESIGN.md` |
| Intended-operation latency naming | [ScyllaDB CO post 2021](https://www.scylladb.com/2021/04/22/on-coordinated-omission/) | blog (cite only) | `load/` |
| uvloop-backed asyncio server | [MagicStack/uvloop](https://github.com/MagicStack/uvloop) | MIT | `server/shard.py` |
| Msgpack structs `gc=False`, tagged unions | [jcrist/msgspec](https://github.com/jcrist/msgspec) | BSD-3-Clause | `server/frames.py` |
| websockets `compression=None`, ping tuning | [python-websockets/websockets](https://github.com/python-websockets/websockets) | BSD-3-Clause | `server/shard.py` |
| PEP 799 profiling.sampling async-aware | [PEP 799](https://peps.python.org/pep-0799/) | PSF | `bench/` |
| py-spy attach under load | [benfred/py-spy](https://github.com/benfred/py-spy) | MIT | `bench/` |
| memray allocation regressions | [bloomberg/memray](https://github.com/bloomberg/memray) | Apache-2.0 | `server/metrics.py` |
| `gc.freeze()` at shard boot | [Python gc docs](https://docs.python.org/3/library/gc.html) | PSF | `server/shard.py` |
| Sans-IO events/effects pattern | [sans-io.readthedocs.io](https://sans-io.readthedocs.io/) | CC-BY | `docs/DESIGN.md` |
| h11 Connection event driver | [python-hyper/h11](https://github.com/python-hyper/h11) | MIT | `core/events.py` shape |
| websockets Protocol sans socket | [python-websockets/websockets protocol](https://github.com/python-websockets/websockets) | BSD-3-Clause | `server/shard.py` |
| FoundationDB BUGGIFY activate/fire | [FoundationDB Buggify.h](https://github.com/apple/foundationdb/blob/master/flow/include/flow/Buggify.h) | Apache-2.0 | `sim/buggify.py` |
| TigerBeetle liveness phase | [tigerbeetle vopr.zig](https://github.com/tigerbeetle/tigerbeetle) | Apache-2.0 | `sim/world.py` |
| Swarm testing fault subsets | Groce et al. ISSTA 2012 | paper | `sim/swarm.py` |
| ddmin on fault token list | Zeller & Hildebrandt TSE 2002 | paper | `sim/minimize.py` |
| Trace hash determinism contract | author SeedKV/dkv `sim/trace.go` | author | `sim/trace.py`, `tests/` |
| deck.gl standalone + H3HexagonLayer | [deck.gl](https://github.com/visgl/deck.gl) | MIT | `web/index.html`, `web/app.js` |
| h3-js v4 global for deck | [uber/h3-js](https://github.com/uber/h3-js) | Apache-2.0 | `web/index.html` |
| MapLibre 5.x UMD basemap renderer | [maplibre-gl-js](https://github.com/maplibre/maplibre-gl-js) | BSD-3-Clause | `web/index.html` |
| Token-free Positron vector style | [OpenFreeMap](https://openfreemap.org/) | MIT project; ODbL data | `web/app.js` |
| Offline PMTiles basemap | [Protomaps](https://protomaps.com/about) | BSD tooling; ODbL data | `web/data/` |
| TLC fetch + NOTICE attribution pattern | [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) | NYC Terms + TLC disclaimer | `data/tlc.py`, `NOTICE` |
| Socrata 2015 lat/lng replay | [NYC Open Data 2yzn-sicd](https://data.cityofnewyork.us/Transportation/2015-Yellow-Taxi-Trip-Data/2yzn-sicd) | NYC Open Data Terms of Use | `data/tlc.py`, `sim/world.py` |
| Taxi zone lookup for spike zones | [TLC zone lookup CSV](https://d37ci6vzurychx.cloudfront.net/misc/taxi+_zone_lookup.csv) | TLC open data | `data/tlc.py`, `bench/` |

---

## Dependencies

| Package | Version | Licence | cp315 | cp315t | Notes |
| --- | ---: | --- | --- | --- | --- |
| h3 | 4.5.1 | Apache-2.0 | yes arm64 wheel | yes arm64 wheel | Core index |
| uvloop | 0.23.0 | MIT | yes universal2 | yes universal2 | Coordinator-verified wheels |
| msgspec | 0.22.0 | BSD-3-Clause | yes | yes | `server/frames.py` |
| websockets | 17.4 | BSD-3-Clause | yes | yes | `compression=None` default override |
| numpy | 2.5.5 | BSD | yes | yes | Batch cost matrices |
| scipy | 1.18.1 | BSD | yes | yes | `linear_sum_assignment`; GIL release in solve |
| prometheus-client | 0.26.0 | Apache-2.0 | py3-none | py3-none | Optional metrics |
| hdrhistogram | 0.10.8 | Apache-2.0 | sdist/build | sdist/build; **GIL on import** | Latency recording |
| rtree | 1.4.1 | MIT | py3-none | same | Bench arm only |
| shapely | 2.2.0 | BSD | yes | yes | Bench optional |
| hypothesis | 6.170.22 | MPL-2.0 | yes | yes abi3t | Tests |
| pytest | 9.2.0 | MIT | py3-none | py3-none | Tests |
| ruff | 0.17.6 | MIT | yes | unclear naming | Lint |
| matplotlib | 3.11.2 | PSF-style stack | yes | yes | Bench plots |
| py-spy | 0.4.4 | MIT | binary | binary | Profiling |
| memray | 1.21.0 | Apache-2.0 | yes | yes | Alloc profiling |
| simloom | 0.5.0 | Apache-2.0 | — | — | Reference only; not runtime |
| **CDN h3-js** | 4.5.0 | Apache-2.0 | n/a | n/a | HTTP 200 pin 2026-11-28 |
| **CDN deck.gl** | 9.4.2 | MIT | n/a | n/a | `dist.min.js` HTTP 200 |
| **CDN maplibre-gl** | 5.6.2 | BSD-3-Clause | n/a | n/a | UMD HTTP 200 |
| **OpenFreeMap Positron** | (hosted) | MIT stack | n/a | n/a | style URL HTTP 200 |
| **TLC Open Data 2yzn-sicd** | 2015 snapshot | NYC Open Data Terms | n/a | n/a | Not CC0 confirmed |

---

## The 5 riskiest assumptions

### 1. p99 < 50 ms end-to-end on one laptop at 10K drivers × 1 Hz + target rider rate

**Assumption:** Server and client open-loop p99 stay under 50 ms through the matching path while holding 10K persistent WebSockets.

**Why it might be false:** Union of **k=8** res-9 driver sets in dense Manhattan can dominate Python set work; generational GC pauses on 3.15; co-located loader and shard contend on the same M3 Max cores; asyncio accept/backpressure at 10K peers.

**Evidence so far:** Synthetic per-message CPU ~0.83 µs; industry cites seconds-scale batching, not dispatch p99 [industry](2026-11-28-technical-hexfare/industry.md); no Hexfare integration benchmark yet.

**Early test:** Custom `load/` with dual histograms; ladder rider rate to knee; split server vs client series [latency](2026-11-28-technical-hexfare/latency.md).

**Fallback:** Publish honest knee curve; soften headline to measured p99 at achieved rider rate; shard horizontally in sim before claiming 500 matches/s.

### 2. Greedy + batched LAP keeps batch solve within the asyncio budget at peak load

**Assumption:** n ≤ ~1000 per batch and ~25–30 ms solves (with GIL released) fit inside 1.5–2 s windows without starving GPS I/O.

**Why it might be false:** Shard-local batches may swell during MSG spike; **2000×2000** ~130 ms; matrix build still holds GIL; multiple shards firing batches align on the same tick.

**Evidence so far:** Coordinator concurrent 1000×1000 timing; Ashlagi theory favors batching when supply is ample [papers](2026-11-28-technical-hexfare/papers.md).

**Early test:** `bench/` batch sizes from TLC replay spike; `profiling.sampling --async-aware` under load.

**Fallback:** Cap candidates per rider; partition batches per res-6 cell; shorten window when Ŝ/D̂ < 0.7; greedy-only mode for latency demos.

### 3. Cross-shard halo + leases stay correct under partition and handoff without Uber's unpublished protocol

**Assumption:** 1-ring res-6 ghosts with `as_of` plus owner leases prevent double-book and lost drivers at borders.

**Why it might be false:** Ghost staleness vs 50 ms budget; lease TTL shorter than peer p99; flapping borders without dwell; duplicate writers if epoch fencing fails.

**Evidence so far:** PETSc/Gray/Shapiro analogies only—no ride-hailing primary protocol [sharding](2026-11-28-technical-hexfare/sharding.md).

**Early test:** `sim/faults.py` epoch fuzz; planted bugs B01/B03/B10; lease expiry races in `sim/invariants.py` [dst](2026-11-28-technical-hexfare/dst.md).

**Fallback:** Narrow cross-shard matches in Phase 1 (single-shard demo); lengthen leases; 2PC only if minimize proves false positives.

### 4. TLC-derived demand plus 10K synthetic drivers reproduce stressful but realistic matcher load

**Assumption:** Friday 2015-01-23 evening window (109,791 pickups) plus stadium zone spike exercises surge and batching meaningfully.

**Why it might be false:** CloudFront parquet is zone-only; GPS noise and (0,0) rows; rider process not 1:1 with historical pickups; driver supply model arbitrary.

**Evidence so far:** Coordinator count on Socrata; zone 186 post-game shape [tlc-data](2026-11-28-technical-hexfare/tlc-data.md).

**Early test:** `data/tlc.py` SoQL checksum; compare H3 demand heatmaps to zone counts; COMSET-style wait metrics [tile38-and-simulators](2026-11-28-technical-hexfare/tile38-and-simulators.md).

**Fallback:** COMSET/fleet-sim profile tables only; synthetic Poisson riders calibrated to observed peaks.

### 5. Deterministic sim replay matches production asyncio ordering for the same effect stream

**Assumption:** One `run_effects()` interpreter keeps `sim/world.py` and `server/shard.py` observationally equivalent for bugs found in sim.

**Why it might be false:** Timer coalescing in asyncio vs virtual heap; WS send ordering; float tie-breaks; `PYTHONHASHSEED` / set iteration leaks in `core/`.

**Evidence so far:** SeedKV Go precedent; h11/websockets sans-IO pattern [dst](2026-11-28-technical-hexfare/dst.md).

**Early test:** `tests/test_determinism.py` same-seed hash; shared `run_effects` in both hosts; ruff banned imports in `core/`.

**Fallback:** Narrow sim to integration tests for I/O boundaries; replay production traces as golden files.

---

## Risks and uncertainties

**Data gaps:** No official h3-py cross-platform latency tables beyond local microbenches; no Tile38/Redis in-process costs at 10K×1 Hz; no modern roam-heavy Tile38 benchmarks; no production dispatch p99 from Uber/Lyft/Grab; Xu KDD'18 PDF not fetched (2 s batch is Medium confidence); numeric surge EWMA/hysteresis ranges synthesized (Low–Medium); legal review of committing small derived TLC samples not performed (Medium).

**Low-confidence claims:** 2018 Tile38 gist ops/s; Beam talk geohash-6 PrimeTime; OpenFreeMap concurrent viewer headroom; jump hash vs HRW at Hexfare's exact S.

**Domain risks:** Surge oscillation (Grab patent); WGC under greedy+dynamic pricing objective conflict; rider strategic relocation (Mulay 2024) not in v1 elasticity model; **geohash2 AGPL** contamination if a dependency slips in.

**Implementation risks:** hdrhistogram sdist friction on clean machines; hdrhistogram on 3.15t; MapLibre 6+ breaks no-build path; OSM raster tile misuse; full-month TLC in git.

---

## Next steps

Phase 1 specification can now fix: **H3 res 9/8/6**; **HRW shard map**; **smart client + peer halo/reserve**; **greedy k=6 default + 1.5 s scipy batches**; **surge EWMA + k-ring + hysteresis**; **dual latency definitions + custom loader + hdrhistogram**; **TLC SoQL window + fetch script**; **CDN-pinned `web/`**; **sim port checklist** (heap, swarm, buggify, trace hash, ddmin, B01–B10). Immediate engineering order: (1) scaffold `core/events.py` sans-IO effects, (2) `core/index.py` + `core/shardmap.py`, (3) `sim/world.py` toy determinism test before matchers, (4) `server/shard.py` + `load/` minimal 1K→10K socket ramp, (5) `bench/` index comparison (H3 vs pygeohash vs rtree) at 1/2/3 km recall, (6) WGC spike scenario on 2015-01-23 with surge on/off. Open spec questions for the author: shard count for NYC v0.1, rider offer rate hypothesis for knee target, and whether Phase 1 demo is single-shard or multi-shard with faults.