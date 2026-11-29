# Industry engineering: real-time dispatch, matching, and surge

Axis: industry engineering posts and talks on real-time dispatch, matching, and surge pricing, as they inform Hexfare (MIT, pure-Python, H3-indexed ride matching with sharded WebSocket servers and a deterministic simulator). Access date for all URLs unless noted: 2026-11-28.

> Conflicts noted: below in §Conflicts and Gaps. Gaps: no primary source publishes end-to-end dispatch **p99** latency for ride matching at 10K-driver scale; exact production batch windows are rarely given as numeric SLAs.

---

## Uber

Uber’s public technical narrative separates **geospatial indexing**, **supply/demand state**, **dispatch optimization (DISCO)**, **ETA scoring**, and **marketplace pricing** into cooperating services rather than one monolith. The 2015–2016 “real-time market platform” material (QCon recap via [High Scalability](https://highscalability.com/how-uber-scales-their-real-time-market-platform/) and [InfoQ](https://www.infoq.com/news/2015/03/uber-realtime-market-platform/), accessed 2026-11-28, confidence: Medium, tier: Established) describes **DISCO** matching supply to demand while planning around drivers who will become free soon, not only idle cars. Driver locations flow into **geo-by-supply**; candidate drivers are filtered geographically, then ranked by **road-network ETA** from the routing engine—not by haversine distance alone (accessed 2026-11-28, confidence: Medium, tier: Established). That architecture targeted roughly **one million location writes per second** and “many multiples” of reads, with driver pings cited as **every four seconds** in the same secondary sources (accessed 2026-11-28, confidence: Medium, tier: Established—primary numeric claim comes from a conference talk, not a current SLA post).

Sharding evolved from **per-city** partitions to **geospatial cell IDs** as keys. The historical stack used Google **S2** at **level 12**, cited as **~3.31–6.38 km²** per cell depending on latitude, with **64-bit cell IDs** as shard keys ([High Scalability](https://highscalability.com/how-uber-scales-their-real-time-market-platform/), accessed 2026-11-28, confidence: Medium, tier: Established). Uber later open-sourced **H3** as the grid for pricing, dispatch analysis, and marketplace aggregation ([H3 introduction](https://www.uber.com/en-US/blog/h3/), accessed 2026-11-28, confidence: High, tier: Primary). H3 exposes **resolutions 0–15** (finer levels ~⅐ parent area), **geoToH3** indexing, **kRing** disk-like neighborhoods, and states explicitly that **surge pricing measures supply and demand in hexagons** per city (accessed 2026-11-28, confidence: High, tier: Primary).

**Ringpop** ([Uber Engineering blog](https://www.uber.com/us/en/blog/ringpop-open-source-nodejs-library/), accessed 2026-11-28, confidence: High, tier: Primary) layers **SWIM gossip**, **consistent hashing** (FarmHash, red-black ring), and **handle-or-forward** routing so stateful geospatial workers own ephemeral driver state without a central DB. Open-source Ringpop is documented as applicable to sharding and aggregation; licence on GitHub is **MIT** (verified via [uber/ringpop-node](https://github.com/uber/ringpop-node), accessed 2026-11-28, confidence: High, tier: Primary).

**Batched matching** is described on Uber’s marketplace product page as waiting **“just a few seconds”** after a request so a batch of rider–driver pairs can be optimized to reduce **average wait time** for the pool, explicitly contrasting with immediate closest-driver greedy matching ([Uber Marketplace Matching](https://www.uber.com/us/en/marketplace/matching/), accessed 2026-11-28, confidence: High, tier: Primary). Uber’s **2025 Algorithmic Transparency Report** reinforces that the matcher optimizes **system-wide** reliability—pairing drivers who are not geographically closest when that improves overall outcomes—including **future pickup** after drop-off ([PDF](https://tb-static.uber.com/prod/uber-static/uber-sites/_pdf/ai-on-uber/Algorithmic_Transparency_7.pdf), accessed 2026-11-28, confidence: High, tier: Primary).

The **July 2025** reinforcement-learning post ([Reinforcement Learning for Modeling Marketplace Balance](https://www.uber.com/us/en/blog/reinforcement-learning-for-modeling-marketplace-balance/), accessed 2026-11-28, confidence: High, tier: Primary) documents production use of a **value function inside the ranking metric** of ride matching, deployed in **400+ cities**, with switchback results of **+0.52% driver earnings** and **−2.2% rider cancellations**. The post names the failure mode of **greedy local balance** creating **future imbalance and surge elsewhere**—a concrete statement of long-horizon coupling between matching and pricing.

**Surge / dynamic pricing** public pages emphasize **hyperlocal** zones, **frequent price updates**, demand–supply imbalance as the primary driver, forecasts, and **manual caps** in emergencies ([Surge pricing overview](https://www.uber.com/us/en/marketplace/pricing/surge-pricing/), accessed 2026-11-28, confidence: High, tier: Primary). Engineering depth on *how* multipliers are computed per hexagon appears in the **near-real-time feature pipeline** post ([Building Scalable Streaming Pipelines](https://www.uber.com/us/en/blog/building-scalable-streaming-pipelines/), accessed 2026-11-28, confidence: High, tier: Primary): events aggregated **per H3 hexagon** in **1-minute** windows; **kRing smoothing** up to **ring 20**; sliding windows up to **32 minutes**; **54 features per hexagon per minute** from combinations of rings **{0,1,2,3,4,5,10,15,20}** and windows **{1,2,4,8,16,32}** minutes; Kafka ingest ~**120k/s**; ~**5M** hexagons tracked; dedup before kRing cuts load to ~**8k/s**; pipeline latency target **under five minutes**; publisher write QPS benchmarks up to ~**120k** with tuned batching. Production schema work mentions grouping **7 hexagons at resolution 9** per row for storage efficiency (same source).

**Gairos** real-time intelligence ([Gairos scalability](https://www.uber.com/us/en/blog/gairos-scalability/), accessed 2026-11-28, confidence: High, tier: Primary) lists marketplace scale for streaming query infrastructure: **1,500+ TB** queryable data, **4.5T+ records**, **20+ clusters**, **>1M events/s** ingress, **4×** concurrent query capacity after sharding/routing redesign, **>80%** cache hit rate—used for surge, max dispatch ETA, and forecasting use cases per the same post.

**DeepETA** ([blog](https://www.uber.com/us/en/blog/deepeta-how-uber-predicts-arrival-times/), accessed 2026-11-28, confidence: High, tier: Primary) states post-processing ML must return within **a few milliseconds**, hybrid **routing-engine + residual ML**, highest-QPS model class at Uber. **Michelangelo** serving notes ([2017 platform post](https://www.uber.com/us/en/blog/michelangelo-machine-learning-platform/), accessed 2026-11-28, confidence: High, tier: Primary) cite **P95 &lt;5 ms** without Cassandra features, **&lt;10 ms** with features, and **250k+ predictions/s** on top models; the **2024** Michelangelo journey post cites **~10M real-time predictions/s** peak platform-wide and DeepETA on the order of **100M+ parameters** trained on **1B+ trips** ([generative AI journey post](https://www.uber.com/us/en/blog/from-predictive-to-generative-ai/), accessed 2026-11-28, confidence: High, tier: Primary).

**What Uber says is hard (documented):** suboptimal global matching under greedy or purely local rules; keeping geospatial index fresh under movement; multi-tenant streaming backpressure (Gairos); **spatial imbalance** addressed partly via RL value signals (2025). **Folklore vs documented:** blog comments and third-party interview prep often cite **2–5 s** batch windows and **~1.25M GPS updates/s** platform-wide—these are **not** in the primary Uber posts reviewed here except the qualitative “few seconds” batching statement.

---

## Lyft

Lyft’s **July 2025** dispatch primer ([Solving Dispatch in a Ridesharing Problem Space](https://eng.lyft.com/solving-dispatch-in-a-ridesharing-problem-space-821d9606c3ff), accessed 2026-11-28, confidence: High, tier: Primary) formalizes production matching as **weighted bipartite matching** on graphs regenerated **every few seconds** on a rolling basis, with explicit trade-off writing between **longer batches** (better global fit, higher compute) and **shorter batches** (faster offers, myopic risk). It names **myopic batch optimization**, **stale movement**, demand/supply volatility, and **wild-goose-chase** style inefficiency as practical concerns, pointing to forecasting, long-horizon weights, and **dynamic rebalancing** as mitigations.

The **2023** reinforcement-learning paper ([arXiv:2310.13810](https://arxiv.org/abs/2310.13810), accessed 2026-11-28, confidence: High, tier: Primary—Uber/Lyft-authored corporate research) documents **batch matching every few seconds**, Hungarian / commercial LP solvers on massive bipartite instances, edge weights encoding **pickup time and wild-goose-chase avoidance**, global rollout in **2021**, switchback outcomes including **−13%** “no driver found” instances, **−3%** cancellations, **+$30M/year** incremental revenue estimate—numbers are **Lyft internal estimates** from experiments, not independent replication.

**PrimeTime (dynamic pricing)** engineering ([Nov 2020 PT evolution](https://eng.lyft.com/dynamic-pricing-to-sustain-marketplace-balance-1d23a8d1be90), accessed 2026-11-28, confidence: High, tier: Primary) describes **undersupply**, **oversupply**, and **extreme undersupply** failure modes; PTv3 as **constrained optimization across networked markets** rather than per-cell heuristics. A **Lyft pricing engineer talk** (Apache Beam meetup transcript via search fetch, accessed 2026-11-28, confidence: Medium, tier: Low) states **geohash precision 6** (“couple of city blocks”) with **per-minute** multiplier computation via **minute cron DAGs**—useful for cell size analogy though YouTube transcripts are secondary.

Early **geospatial indexing** patterns appear in Lyft’s **Redis geohash** deck ([SlideShare PDF](https://www.slideshare.net/slideshow/geospatial-indexing-at-scale-the-15-million-qps-redis-architecture-powering-lyft/76662828), accessed 2026-11-28, confidence: Low, tier: Low): **geohash level 5** sorted sets, **30-second** score eviction on driver keys, dual string+zset model—historic architecture, not necessarily current H3 usage. Lyft’s 2020+ posts discuss geohash/**H3/S2** interchangeably as conceptual cells for efficiency metrics ([quantifying efficiency](https://eng.lyft.com/quantifying-efficiency-in-ridesharing-marketplaces-affd53043db2), accessed 2026-11-28, confidence: Medium, tier: Primary) without committing to a single index in production.

**2026 marketplace research** from Lyft ([arXiv HTML simulation paper](https://arxiv.org/html/2603.21531), accessed 2026-11-28, confidence: Medium, tier: Primary) describes **fixed-length dispatch cycles** “every few seconds” per region and simulation match times ~**39–43 s** under notification policies—simulation, not production SLA.

**Documented vs folklore:** “**15 million QPS**” on Redis and “**millions of decisions per second**” (2025 blog prose) are scale rhetoric without breakdown of read vs write paths. **Per-market second-level batch constants** (e.g. 2 s suburbs / 5 s Manhattan) appear in **third-party HLD summaries only**—not Lyft primary posts ([HLD Handbook](https://hld.handbook.academy/curriculum/case-studies/ride-hailing/), accessed 2026-11-28, confidence: Low, tier: Low).

---

## DoorDash

DoorDash’s dispatch stack is explicitly **two-stage: ML predictions → mixed-integer optimization (DeepRed family)** ([ML + optimization dispatch](https://careersatdoordash.com/blog/using-ml-and-optimization-to-solve-doordashs-dispatch-problem/), accessed 2026-11-28, confidence: High, tier: Primary). The optimizer scores batching, **deliberate dispatch delay** near predicted order-ready times, and tradeoffs between **Dasher efficiency** and **consumer delivery speed**. The **Feb 2020** optimization post ([next-gen MIP dispatch](https://careersatdoordash.com/blog/next-generation-optimization-for-dasher-dispatch-at-doordash/), accessed 2026-11-28, confidence: High, tier: Primary) states the **MIP runs on regional shards multiple times per minute**, replaces one-order Hungarian matching with **vehicle-routing-style** binary assignment variables, and reports **Gurobi ~10× faster** than Hungarian on their instances (and **~34× vs CBC** in solver selection benchmarks). Shadow dual-optimizer logging found **&gt;99%** agreement with legacy output before cutover.

**Sharding:** routing optimization notes **geographic shards** for DeepRed route code ([ruin-and-recreate scaling post](https://careersatdoordash.com/blog/scaling-a-routing-algorithm-using-multithreading-and-ruin-and-recreate/), accessed 2026-11-28, confidence: Medium, tier: Primary) mention minute-scale execution on **10k-delivery** instances—delivery domain, not ride-hail, but analogous **regional partition + periodic re-solve** pattern.

**Hard problems (documented):** network effects in experimentation; **overfitting** optimizer coefficients to past conditions; ML/optimization **interface drift**; variance in travel-time and acceptance models.

DoorDash does not publish **H3** for dispatch in these posts; spatial partitioning is described as **regional boundaries** only.

---

## Grab

Grab’s **2019** supply–demand analytics post ([engineering.grab.com](https://engineering.grab.com/understanding-supply-demand-ride-hailing-data), accessed 2026-11-28, confidence: High, tier: Primary) defines supply/demand in **short time slots**, aggregates to **geohash precision y** (unspecified numeric precision in the article), maps supply to **neighboring geohashes** with distance-weighted fractional availability, and uses **supply–demand ratio and difference** per (geohash, timeslot)—analytic grain similar in spirit to per-cell surge inputs. Public help-centre copy confirms **latitude/longitude zones** with **per-zone surge** ([Grab Help](https://help.grab.com/merchant/en-ph/10550218728473-What-is-surge-pricing), accessed 2026-11-28, confidence: Medium, tier: Primary).

Grab’s **US patent application 20230072591** (accessed via legal index, 2026-11-28, confidence: Medium, tier: Primary) documents engineering pain with **multiplicative surge** causing **oscillation** when multipliers hover near 1.0, and proposes **control-theoretic** pricing on **geohash-level** areas with signals updated about **every one minute** (smoothed and raw supply/demand). This corroborates **surge smoothing** and **oscillation** as first-class reliability risks.

Operational posts use **geohash integer bucketing** for spike handling ([Spampede performance post](https://engineering.grab.com/preventing-app-performance-degradation-due-to-sudden-ride-demand-spikes), accessed 2026-11-28, confidence: High, tier: Primary)—CPU-cheap location buckets, not H3.

**No sources found for** Grab production dispatch **batch window length** or **published p99 matching latency** in the materials reviewed.

---

## Cross-industry patterns (synthesis)

Across Uber, Lyft, and DoorDash, published designs converge on: **(1)** a hot **geospatial index** sharded by cell or region; **(2)** **periodic batch optimization** (seconds for rides, sub-minute for delivery MIP); **(3)** **ETA- or cost-weighted assignment** rather than pure distance; **(4)** **cellular surge** from supply/demand counts with **spatial smoothing** (Uber kRing; Lyft/Grab geohash zones); **(5)** explicit handling of **wild goose chase**, **oscillating surge**, and **stale GPS**. None of the primary engineering posts reviewed commit to **sub-50 ms p99** for a full match path including graph build, ETA fan-out, and offer—only **ETA model inference** budgets of a few to tens of milliseconds.

---

## Per-source table

| Source | What it describes | Idea worth borrowing | Licence / terms | Where in Hexfare |
| --- | --- | --- | --- | --- |
| [Uber H3 (2018)](https://www.uber.com/en-US/blog/h3/) | Hex grid for surge, dispatch analysis; res 0–15; kRing | Hex buckets + hierarchical parent cells for shard keys | Blog: read only, cite; [H3](https://github.com/uber/h3) Apache-2.0 | `core/index.py`, `core/surge.py`, `data/tlc.py` |
| [High Scalability / InfoQ DISCO (2015)](https://highscalability.com/how-uber-scales-their-real-time-market-platform/) | DISCO pipeline, S2 L12 shards, ETA rank, 1M writes/s goal, 4s pings | Two-phase: cell filter → ETA sort; cell-id sharding | Read only, cite (secondary) | `core/matcher.py`, `core/shardmap.py`, `server/shard.py` |
| [Uber Ringpop (2016)](https://www.uber.com/us/en/blog/ringpop-open-source-nodejs-library/) | SWIM + consistent hash + forward for geospatial workers | Hash-ring ownership of driver state | Blog + MIT `ringpop-node` | `server/shard.py`, `server/peer.py` |
| [Uber Marketplace Matching](https://www.uber.com/us/en/marketplace/matching/) | Few-second batching vs greedy; system-level wait | Configurable batch window in simulator | Read only, cite | `core/batch.py`, `sim/world.py` |
| [Uber RL matching (2025)](https://www.uber.com/us/en/blog/reinforcement-learning-for-modeling-marketplace-balance/) | Value signal in ranking; 400+ cities; +0.52% / −2.2% | Long-horizon weight hook (even if heuristic first) | Read only, cite | `core/matcher.py`, `core/reserve.py` |
| [Uber streaming surge features](https://www.uber.com/us/en/blog/building-scalable-streaming-pipelines/) | 1-min H3 aggregates, kRing-20, multi-minute windows | Surge smoothing + multi-timescale demand | Read only, cite | `core/surge.py`, `sim/invariants.py` |
| [Uber Gairos (2021)](https://www.uber.com/us/en/blog/gairos-scalability/) | Real-time query sharding at marketplace scale | Separate hot operational metrics from matcher path | Read only, cite | `server/metrics.py`, `bench/` |
| [Uber DeepETA (2022)](https://www.uber.com/us/en/blog/deepeta-how-uber-predicts-arrival-times/) | Hybrid route + ML residual; few-ms inference budget | Stub ETA provider behind matcher interface | Read only, cite | `core/matcher.py` (future ETA module) |
| [Lyft dispatch (Jul 2025)](https://eng.lyft.com/solving-dispatch-in-a-ridesharing-problem-space-821d9606c3ff) | Bipartite batch every few seconds; myopia | Document batch trade-offs in `DESIGN` | Read only, cite | `core/batch.py`, `docs/DESIGN.md` |
| [Lyft RL paper (2023)](https://arxiv.org/abs/2310.13810) | Batch Hungarian/LP; weight vector incl. wild-goose-chase | Pluggable edge-weight vector in batch solver | Read only, cite | `core/batch.py`, `load/` |
| [Lyft PrimeTime (2020)](https://eng.lyft.com/dynamic-pricing-to-sustain-marketplace-balance-1d23a8d1be90) | Undersupply/oversupply; optimized PTv3 | Constrained surge caps + balance objective | Read only, cite | `core/surge.py`, `core/reserve.py` |
| [Lyft geohash Redis deck](https://www.slideshare.net/slideshow/geospatial-indexing-at-scale-the-15-million-qps-redis-architecture-powering-lyft/76662828) | Geohash zset + TTL eviction | Stale driver purge policy | Read only, cite (deck) | `core/index.py`, `sim/faults.py` |
| [DoorDash MIP dispatch (2020)](https://careersatdoordash.com/blog/next-generation-optimization-for-dasher-dispatch-at-doordash/) | Regional MIP multiple times/minute; batch routes | Periodic re-solve loop per region shard | Read only, cite | `core/batch.py`, `server/shard.py` |
| [DoorDash ML+opt (2021)](https://careersatdoordash.com/blog/using-ml-and-optimization-to-solve-doordashs-dispatch-problem/) | Score offers; intentional delay | Reserve/dispatch delay for in-flight drivers | Read only, cite | `core/reserve.py` |
| [Grab supply/demand (2019)](https://engineering.grab.com/understanding-supply-demand-ride-hailing-data) | Geohash SD ratio/difference | Per-cell effective supply with distance weights | Read only, cite | `core/surge.py` |
| [Grab pricing patent (2023)](https://exa.ai/library/legal/patent/n1qxf8jbjb0) | Surge oscillation; geohash control; ~1 min updates | Rate-limit multiplier changes; smoothed inputs | Patent: read only, cite | `core/surge.py` |
| [Uber Algorithmic Transparency (2025 PDF)](https://tb-static.uber.com/prod/uber-static/uber-sites/_pdf/ai-on-uber/Algorithmic_Transparency_7.pdf) | System-wide matcher goals | Metrics: wait + empty miles, not greedy distance | Read only, cite | `sim/invariants.py`, `bench/` |

---

## Concrete parameters

| Company | Parameter | Value | Source |
| --- | --- | --- | --- |
| Uber | Geospatial shard cell (historical S2) | Level 12, ~3.31–6.38 km² | [High Scalability](https://highscalability.com/how-uber-scales-their-real-time-market-platform/) |
| Uber | Geo index write goal | ~1M writes/s | Same |
| Uber | Driver location ping (cited 2015 arch) | ~every 4 s | Same |
| Uber | H3 resolutions | 0–15 | [H3 blog](https://www.uber.com/en-US/blog/h3/) |
| Uber | Surge/feature hex aggregation window | 1 min base | [Streaming pipelines](https://www.uber.com/us/en/blog/building-scalable-streaming-pipelines/) |
| Uber | Surge spatial smoothing | kRing up to ring 20 | Same |
| Uber | Surge feature windows | 1,2,4,8,16,32 min | Same |
| Uber | Surge pipeline ingest | ~120k Kafka msg/s | Same |
| Uber | Match batching (product) | “Few seconds” | [Marketplace matching](https://www.uber.com/us/en/marketplace/matching/) |
| Uber | DeepETA inference budget | Few ms | [DeepETA](https://www.uber.com/us/en/blog/deepeta-how-uber-predicts-arrival-times/) |
| Uber | Michelangelo online P95 | &lt;5–10 ms | [Michelangelo](https://www.uber.com/us/en/blog/michelangelo-machine-learning-platform/) |
| Uber | RL matching switchback | +0.52% earnings, −2.2% cancellations | [RL balance (2025)](https://www.uber.com/us/en/blog/reinforcement-learning-for-modeling-marketplace-balance/) |
| Lyft | Match cycle | Every few seconds | [Dispatch 2025](https://eng.lyft.com/solving-dispatch-in-a-ridesharing-problem-space-821d9606c3ff) |
| Lyft | PrimeTime cell (talk) | Geohash-6, ~city block | [Beam talk transcript](https://www.youtube.com/watch?v=oQHyLfiv8Aw) (tier: Low) |
| Lyft | PrimeTime refresh (legacy talk) | 1 min jobs | Same |
| Lyft | Driver index TTL (historic deck) | 30 s zset eviction | [SlideShare](https://www.slideshare.net/slideshow/geospatial-indexing-at-scale-the-15-million-qps-redis-architecture-powering-lyft/76662828) |
| DoorDash | Optimizer cadence | Multiple times per minute per region | [MIP dispatch](https://careersatdoordash.com/blog/next-generation-optimization-for-dasher-dispatch-at-doordash/) |
| DoorDash | MIP vs Hungarian speed | ~10× (Gurobi) | Same |
| Grab | Pricing area | Geohash / lat-lon zones | [Supply/demand](https://engineering.grab.com/understanding-supply-demand-ride-hailing-data), [Patent](https://exa.ai/library/legal/patent/n1qxf8jbjb0) |
| Grab | Surge signal update (patent) | ~1 min | Patent |

---

## Recommendations for Hexfare defaults

These map industry-documented patterns to Hexfare’s MIT simulator/shard design without treating unpublished folklore as targets.

**Indexing and sharding.** Use **H3** (Apache-2.0) as in `core/index.py`, with **resolution 9** as a sane default city cell (~0.1 km edge scale per H3 docs) for driver buckets, and a **coarser parent resolution 7 or 6** for `core/shardmap.py` region keys—analogous to Uber’s hierarchical indexing and DoorDash regional optimizers. Store **last-seen timestamp** per driver and drop or down-rank entries older than **30 s** (Lyft historic TTL) or **2× ping period**, whichever matches the sim’s **1 Hz** GPS hypothesis.

**GPS rate.** Industry posts cite **1–4 s** effective update periods for production ride-hail (Uber secondary **4 s**; Lyft **30 s** index eviction). Hexfare’s **1 Hz** sim is **more aggressive than Uber’s 2015 cited ping rate**—valid as stress test, not as “industry default.” Document the gap in benchmarks.

**Matching.** Implement **`core/batch.py`** on a **2–5 s** default window for dense scenarios and **greedy `core/matcher.py`** for baseline, aligned qualitatively with Uber/Lyft “few seconds” language—not the **30 s** figure from third-party interview sims ([DataInterview](https://www.datainterview.com/ab-testing-lab/batch-dispatch), tier: Low). Minimize **sum of pickup ETAs** or wait proxy first; add a **reserve** term in `core/reserve.py` for drivers near high-demand hexes (Lyft myopia / Uber future-supply narrative).

**Surge.** In `core/surge.py`, bucket supply/demand per cell on **1 s or 5 s ticks** for sim fidelity, but apply **exponential or kRing-style smoothing** over **1–3 parent rings** at the same resolution to avoid Grab/Uber-documented **boundary oscillation**. Update multipliers at most **once per 30–60 s** with **max step** caps (Grab patent oscillation lesson). Align heatmap output with **per-cell ratio**, not multiplicative feedback without damping.

**Latency contract.** Treat **p99 &lt;50 ms** for full match as **Hexfare hypothesis**: public sources support **milliseconds-class ML ETA** and **seconds-class batching**, not end-to-end dispatch p99. Bench should split **index lookup**, **candidate generation (kRing k≈2–3)**, **assignment solve**, and **WebSocket fan-out** (`server/frames.py`, `server/metrics.py`).

**Sharding server.** Mirror Ringpop’s **owner-forward** pattern in `server/peer.py`: consistent hash on H3 cell → shard process; gossip/health optional in sim via `sim/faults.py`.

---

## Conflicts and Gaps

**Sources disagree on spatial index.** Uber’s 2015 DISCO recap emphasizes **S2 level 12** sharding; 2018+ Uber posts standardize on **H3** for marketplace analytics and surge features. **Likely difference:** migration over years; both use **hierarchical cell IDs as shard keys**. Hexfare should use **H3 only**, but benchmark cell areas against **~3 km²** legacy S2 shards if modeling “metro dispatch region” size.

**Sources disagree on batch duration numerics.** Uber/Lyft primaries say **“few seconds”**; Lyft RL paper and 2025 blog avoid exact constants; third-party HLD content claims **2 s vs 5 s** per market (**tier: Low**). **Using conservative baseline: 3 s default** in Hexfare docs until measured.

**Uber 30 s batch window.** Popular in interview-prep sims ([DataInterview](https://www.datainterview.com/ab-testing-lab/batch-dispatch))—explicitly **not Uber production data**. Do not calibrate Hexfare to 30 s on that basis.

**GPS frequency.** Hexfare target **1 Hz** vs Uber cited **0.25 Hz (4 s)**—impacts write load and staleness models.

**No sources found for:** production **p99/p50 dispatch latency** budgets across Uber/Lyft/Grab matching stacks at **10k** drivers; **Lyft H3** in current production geo index; **DoorDash-style MIP** in ride-hail (delivery-specific).

**Folklore to keep out of defaults:** global **15M QPS** Lyft figure without workload breakdown; **Michelangelo 10M predictions/s** as Hexfare laptop target; any **single** universal H3 resolution for both dispatch and surge (Uber uses **multi-resolution** features and storage grouping at **res 9** in streaming post).

---

*End of industry axis.*