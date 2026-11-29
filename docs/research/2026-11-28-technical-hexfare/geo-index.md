# Geospatial Indexing for Moving Objects

**Axis:** Geospatial indexing for real-time driver location and pickup search in Hexfare.  
**Access date for all citations:** 2026-11-28.  
**Repo SHAs (shallow clone):** uber/h3 `0313582`, uber/h3-py `004fb3b`, HydroniumLabs/h3o `e391d84`, redis/redis `15d1944`, google/s2geometry `677c8ce`, Toblerity/rtree `72d4f67`, wdm0006/pygeohash `955818e`, tidwall/tile38 `3b354ae`.

---

## Findings

### H3 resolution ladder for Hexfare

The proposed triple—driver cells at resolution 9, surge aggregation at resolution 8, and shard keys at resolution 6—aligns well with Uber’s published cell statistics and with measurements on a Manhattan sample point (40.758°N, 73.985°W) using h3-py 4.5.1 on Python 3.15 [uber/h3 restable](https://github.com/uber/h3/blob/0313582/website/docs/library/restable.md) (accessed 2026-11-28, confidence: High, tier: Primary); local h3-py run (accessed 2026-11-28, confidence: High, tier: Primary).

At resolution 6, the documented average hexagon edge length is 3.725 km and average hexagon area is about 36.1 km² (authalic WGS84 sphere) [uber/h3 restable](https://github.com/uber/h3/blob/0313582/website/docs/library/restable.md) (accessed 2026-11-28, confidence: High, tier: Primary). A `cell_to_parent` from a NYC res-9 driver cell yields a stable res-6 parent suitable as a regional shard key (`core/shardmap.py`, `server/shard.py`). At resolution 8, average edge length is 531 m and average area about 0.737 km²—coarse enough to smooth demand/supply for `core/surge.py` without blending entire boroughs. At resolution 9, average edge length is 201 m and area about 0.106 km² (~330 m mean width), appropriate for indexing 1 Hz GPS ticks in `core/index.py` while keeping per-cell driver sets small in dense Manhattan.

Cell counts follow \(c(r) = 2 + 120 \cdot 7^r\) with exactly twelve pentagons at every resolution [uber/h3 restable](https://github.com/uber/h3/blob/0313582/website/docs/library/restable.md) (accessed 2026-11-28, confidence: High, tier: Primary); global pentagon rarity is therefore not a NYC-specific concern (see below).

### k-rings, `grid_disk`, and pickup radius (1–3 km)

The filled disk `grid_disk(origin, k)` returns all cells with grid distance \(\le k\). The library documents output size up to \(3k(k+1)+1\) via `maxGridDiskSize` [uber/h3 algos.c](https://github.com/uber/h3/blob/0313582/src/h3lib/lib/algos.c) commit `0313582` (accessed 2026-11-28, confidence: High, tier: Primary). The hollow annulus `grid_ring(origin, k)` is the set difference between disks \(k\) and \(k-1\) [uber/h3-py basic_str API](https://github.com/uber/h3-py/blob/004fb3b/src/h3/api/basic_str/__init__.py) commit `004fb3b` (accessed 2026-11-28, confidence: High, tier: Primary).

For NYC res-9 cell `892a100d67bffff`, measured max great-circle distance from cell center to any `grid_disk` member center was: k=1 → 360 m (7 cells), k=2 → 721 m (19), k=3 → 1.08 km (37), k=4 → 1.44 km (61), k=5 → 1.80 km (91), k=6 → 2.16 km (127), k=7 → 2.52 km (169), k=8 → 2.88 km (217). These distances track \(\approx k \times 360\) m because res-9 edge length is ~201 m and neighbor center spacing is ~1.73× edge. Practical mapping: **k=3** for ~1 km search, **k=6** for ~2 km, **k=8** for ~3 km (local benchmark, accessed 2026-11-28, confidence: High, tier: Primary). Using `grid_ring` alone under-covers disks (e.g. k=3 ring has 18 cells vs 37 in the full disk); pickup search should use `grid_disk` or `grid_disk_distances` then filter by haversine in `core/matcher.py`.

The C implementation tries `gridDiskDistancesUnsafe` first and falls back to a recursive safe path that memset-clears output when pentagon distortion is encountered [uber/h3 algos.c](https://github.com/uber/h3/blob/0313582/src/h3lib/lib/algos.c) (accessed 2026-11-28, confidence: High, tier: Primary). Hydronium’s h3o Rust crate mirrors that pattern: `grid_disk` calls `grid_disk_fast` then `grid_disk_safe` [HydroniumLabs/h3o cell.rs](https://github.com/HydroniumLabs/h3o/blob/e391d84/src/index/cell.rs) commit `e391d84` (accessed 2026-11-28, confidence: High, tier: Primary)—a useful design note if Hexfare ever wraps native H3 with explicit fast/safe tiers.

`compact_cells` / `uncompact_cells` collapse contiguous cell sets hierarchically [uber/h3 indexing highlights](https://github.com/uber/h3/blob/0313582/website/docs/highlights/indexing.md) (accessed 2026-11-28, confidence: High, tier: Primary). That is secondary for live driver buckets but could shrink cold surge snapshots or shard boundary descriptors in `core/shardmap.py`.

### Pentagons and NYC

H3 places exactly twelve pentagons per resolution at icosahedron vertices [uber/h3 terminology](https://github.com/uber/h3/blob/0313582/website/docs/library/terminology.md) (accessed 2026-11-28, confidence: High, tier: Primary). For NYC’s res-9 driver cell, `is_pentagon` is false, and the closest res-9 pentagon lies roughly **2,000 km** away (northern Canada/Greenland face) [local h3-py run](accessed 2026-11-28, confidence: High, tier: Primary). **No pentagon lies near NYC** at any resolution relevant to Hexfare; `grid_disk` and `grid_ring` near Manhattan follow normal hex topology.

When the origin *is* a pentagon (`821c07fffffffff` in tests), `grid_disk(h, 1)` returns six neighbors (not seven) [uber/h3-py test_h3.py](https://github.com/uber/h3-py/blob/004fb3b/tests/test_lib/test_h3.py) commit `004fb3b` (accessed 2026-11-28, confidence: High, tier: Primary). `grid_ring` on a pentagon omits the origin and still yields five cells at k=1 in the same test file. Hexfare does not need pentagon-safe code paths for NYC sharding, but a global product would still need safe APIs or h3o-style fallback for arctic/oceanic cells.

### h3-py v4 per-call latency (local)

On this machine (Python 3.15, h3 4.5.1, ARM), microbenchmarks were: `latlng_to_cell` ≈ **0.47 µs/call** (100k draws); `grid_disk` k=1 ≈ **2.2 µs**, k=2 ≈ **4.1 µs**, k=3 ≈ **6.9 µs**, k=5 ≈ **14.9 µs** (accessed 2026-11-28, confidence: Medium, tier: Primary—single machine, no official h3-py published suite found in repo). **No sources found for** upstream h3-py CI microbenchmarks beyond unit tests in `tests/test_lib/`. At 10k drivers × 1 Hz, naïve full re-indexing is ~5 ms/s for point conversion alone; most ticks should skip bucket moves when the cell is unchanged (see update pattern).

### Moving-object update pattern and comparator systems

**H3 inverted index (recommended for Hexfare):** Store `last_cell: dict[driver_id, H3Cell]` and `buckets: dict[H3Cell, set[driver_id]]`. On each location event in `core/index.py`: compute `new = latlng_to_cell(lat, lng, 9)`; if `new == last_cell[id]`, return; else `buckets[last].discard(id)` (delete empty buckets), `buckets[new].add(id)`, update `last_cell`. Update cost is O(1) average for set/dict work plus one `latlng_to_cell`. At ~30 mph (~13 m/s), a driver crosses a res-9 edge roughly every 15 s on average (order-of-magnitude), so many 1 Hz ticks are no-ops—this amortization is important for the 50 ms p99 hypothesis.

**Redis GEO:** `GEOADD` encodes WGS84 into a 52-bit geohash score and delegates to `ZADD`, so an update with the same member name rewrites the score in place (logarithmic tree cost, no separate delete) [redis/geo.c geoaddCommand](https://github.com/redis/redis/blob/15d1944/src/geo.c) commit `15d1944` (accessed 2026-11-28, confidence: High, tier: Primary). `GEOSEARCH` computes neighbor geohash boxes via `geohashCalculateAreasByShapeWGS84`, scans matching sorted-set ranges, then filters by true distance [redis/geo.c georadiusGeneric](https://github.com/redis/redis/blob/15d1944/src/geo.c) (accessed 2026-11-28, confidence: High, tier: Primary). Geohash step width is chosen from radius via `geohashEstimateStepsByRadius` [redis/geohash_helper.c](https://github.com/redis/redis/blob/15d1944/src/geohash_helper.c) (accessed 2026-11-28, confidence: High, tier: Primary). This is a **global sorted-set plus multi-box filter**, not a per-cell bucket; query cost grows with candidates in the bounding boxes, not with ring size k.

**Tile38:** Object geometry indexing defaults to R-tree (`IndexGeometryKind = geometry.RTree`) with tidwall’s in-memory R-tree [tidwall/tile38 server.go](https://github.com/tidwall/tile38/blob/3b354ae/internal/server/server.go) commit `3b354ae` (accessed 2026-11-28, confidence: High, tier: Primary). Geohash appears for HASH wire formats and scanner precision, not as the primary mover index. **No sources found for** isolated Tile38 SET-vs-NEARBY microsecond costs without running the server.

**Python R-tree (libspatialindex via rtree):** Local benchmark with 10k points: bbox intersection query ≈ **56 µs**; paired delete+insert update ≈ **489 µs** (accessed 2026-11-28, confidence: Medium, tier: Primary). Updates require explicit remove+insert because the index key is the old bounding box.

**Shapely STRtree:** `query_nearest` with max_distance ≈ **3.8 µs** on 10k points in one local run; rebuilding the tree for 10k points ×10 took ~1.5 ms total (accessed 2026-11-28, confidence: Medium, tier: Primary). STRtree is batch-oriented—dynamic fleets need periodic rebuilds or a separate structure, unlike H3 buckets.

**Google S2:** Cells are 64-bit IDs with Hilbert-curve positions on six cube faces; hierarchical parent/child relations support containment queries [google/s2geometry s2cell_id.h](https://github.com/google/s2geometry/blob/677c8ce/src/s2/s2cell_id.h) commit `677c8ce` (accessed 2026-11-28, confidence: High, tier: Primary). S2 is strong for spherical predicates and global routing but has no first-class “k-ring of neighbors” equivalent to `grid_disk`; integrating S2 for NYC matching would mean custom neighbor expansion or S2RegionCoverer-based queries—heavier than H3 for Hexfare’s stated design.

### Geohash library candidate for experiments

**pygeohash** (wdm0006/pygeohash, MIT, verified `LICENSE.txt` commit `955818e`) runs on Python 3.15 and matches the Redis-style base32 hashes (e.g. `dr5rs14yejbs` for 40.7, -74) [local run](accessed 2026-11-28, confidence: High, tier: Primary). **geohash2 1.1 on PyPI is AGPL-3.0** (verified license file in wheel sdist)—**not suitable** for embedding in an MIT Hexfare core without license contamination. **python-geohash** did not build on Python 3.15 here (Rust extension). For the lookup experiment, prefer **pygeohash** or a minimal encoder aligned with [redis/geohash.c](https://github.com/redis/redis/blob/15d1944/src/geohash.c) (BSD-style header).

---

## Per-source table

| Source | What it does | Idea worth borrowing | Licence (verified) | Where in Hexfare |
|--------|----------------|----------------------|-------------------|------------------|
| uber/h3 `0313582` | Reference C library: indexing, `grid_disk`/`grid_ring`, compact/uncompact, pentagon handling | Resolution stats, `maxGridDiskSize` formula, safe/unsafe disk split | Apache-2.0 (`LICENSE`) | `core/index.py`, `core/shardmap.py`, `bench/` |
| uber/h3-py `004fb3b` | Python bindings (v4 string cells, Cython `_cy`) | Primary `h3` dependency; pentagon test vectors | Apache-2.0 (`LICENSE`) | `core/index.py`, `core/surge.py`, `web/` |
| HydroniumLabs/h3o `e391d84` | Rust H3 with `grid_disk_fast` → `grid_disk_safe` fallback | Fast-then-safe neighbor expansion pattern | BSD-2-Clause (`LICENSE`) | Reference only (MIT stack stays Python); `bench/` ideas |
| redis/redis `15d1944` | GEO = geohash-scored ZSET + box scan + haversine filter | Geohash baseline design for A/B; step estimation by radius | File headers BSD-style; repo also tri-licensed for new Redis 8 code (`LICENSE.txt`) | `bench/` geohash arm; not production store |
| google/s2geometry `677c8ce` | Spherical geometry, S2CellId Hilbert hierarchy | Parent/child cell IDs for sharding theory | Apache-2.0 | Unlikely in v1; contrast in `docs/DESIGN.md` |
| Toblerity/rtree `72d4f67` | Python wrapper over libspatialindex R-tree | Dynamic object delete+insert baseline | MIT (`LICENSE.txt`) | `bench/` R-tree arm |
| Shapely STRtree (PyPI 2.x) | Sort-Tile-Recursive tree on geometry | Bulk static nearest-neighbor baseline | BSD-3-Clause (Shapely project) | `bench/` optional static query arm |
| wdm0006/pygeohash `955818e` | MIT geohash encode/decode/neighbors | Geohash index experiment dependency | MIT (`LICENSE.txt`) | `bench/` geohash arm |
| tidwall/tile38 `3b354ae` | Real-time geo DB: R-tree index, geohash in protocol | External reference architecture for mover+geofence | MIT (`LICENSE`) | Contrast with in-process `core/index.py` |

---

## Recommendations for Hexfare

**Resolutions (numeric):** Keep **res 9** drivers (~201 m edge, ~0.106 km² mean hex area), **res 8** surge (~531 m edge, ~0.737 km²), **res 6** shard key (~3.72 km edge, ~36.1 km²). Derive surge bucket with `cell_to_parent(driver_cell, 8)` and shard with `cell_to_parent(driver_cell, 6)` on cell change or lazily at query time in `core/surge.py` / `core/shardmap.py`.

**Pickup search:** Expand rider cell with `grid_disk(rider_cell, k)` using **k=3 (~1 km), k=6 (~2 km), k=8 (~3 km)** then haversine prune before `core/matcher.py` greedy scoring. Prefer disk over ring. Cell counts 37 / 127 / 217 respectively at NYC sample—budget union of driver sets across those cells.

**Index structure:** `dict[H3Cell, set[DriverId]]` plus `dict[DriverId, H3Cell]` for O(1) moves; optional `dict[H3Cell_res8, SurgeState]` updated only when parent-8 changes. No Redis/Tile38 in the hot path for v1—pure in-memory structures in the sans-IO core (`core/index.py`, events in `core/events.py`).

**Experiment design (H3 vs geohash vs R-tree):** Use one deterministic trace from `sim/swarm.py` or TLC-derived `data/tlc.py` with **10k drivers, 1 Hz, NYC bounding box**. Implement three in-process indexes behind a shared interface: (1) H3 res-9 buckets + `grid_disk` query; (2) geohash **prefix buckets** at precision chosen so box width ≈ pickup radius (mirror `geohashEstimateStepsByRadius` logic from Redis); (3) `rtree.Index` with point IDs, delete+insert on move. For each pickup radius **1, 2, 3 km**, measure: update throughput, query time to collect candidate IDs, and **post-filter** haversine recall (must be 100% vs brute force). Report p50/p99 on the same hardware noted in the parent research brief. Warm vs cold: pre-fill index before timed window. **Do not** compare against geohash2 (AGPL). Publish results under `bench/` with msgspec-friendly structs matching `server/metrics.py` style.

---

## Risks and assumptions

- **50 ms p99** for end-to-end matching is unproven; H3 point ops are cheap but **k=8 disk unions over hot cells** in Manhattan could produce large candidate sets and dominate Python set algebra in `core/batch.py`.
- **Res-9 cell area variance** (max/min hex area ratio ~1.99 at res 9 per [uber/h3 restable](https://github.com/uber/h3/blob/0313582/website/docs/library/restable.md)) means edge-length-based k mapping is approximate; haversine filter is mandatory.
- **Sharding at res 6** may split cross-border routes; peer link logic in `server/peer.py` must handle drivers near parent-6 edges.
- **R-tree / STRtree** update costs or rebuild jitter may look better on paper for queries but worse at 1 Hz × 10k for in-process Python.
- Assuming **h3-py** remains the only native dependency is reasonable (Apache-2.0 OK with MIT) but pins ABI to Cython wheels on 3.15t experiments.

---

## Conflicts and Gaps

**Conflicts:** None material between H3 docs and local measurements for edge length at res 6–9; `cell_area` on a sample NYC cell matches the published average order of magnitude.

**Gaps:**
- **No sources found for** official cross-platform h3-py latency tables in-repo beyond the example timings in [h3-py api_comparison.md](https://github.com/uber/h3-py/blob/004fb3b/docs/api_comparison.md) and the external [time_h3_apis notebook](https://github.com/uber/h3-py-notebooks/blob/master/notebooks/time_h3_apis.ipynb) (accessed 2026-11-28, confidence: Medium, tier: Established); local microbenchmarks above are supplementary.
- **No sources found for** Tile38 or Redis in-process update/query latencies on this hardware (only source-level algorithmic costs).
- **No sources found for** `core/index.py` implementation (Hexfare repo skeleton only)—recommendations map to the module map from the study brief.
- **geohash2** discarded due to AGPL; **python-geohash** not validated on 3.15.

---

> Conflicts noted: none on resolution sizing. Gaps: Tile38/Redis microbenchmarks, upstream h3-py perf suite.