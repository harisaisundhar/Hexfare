# Academic literature: surge pricing, online matching, and assignment algorithms

Research axis for [Hexfare](..) (MIT, pure-Python 3.15, H3 grid, greedy vs batched matching). Access date for all citations: **2026-11-28**.

---

## Castillo, Knoepfle, and Weyl — wild goose chases and surge pricing

The ride-hailing literature’s central failure-mode paper argues that first-dispatch (greedy) matching plus insufficient rationing of demand yields **wild goose chases (WGCs)**: idle drivers become scarce, pickup distances rise, occupied time on chases crowds out completions, earnings fall, supply exits, and the market can collapse ([Castillo et al., EC 2017 working paper](https://conference.nber.org/confer/2017/MDf17/Castillo_Knoepfle_Weyl.pdf), accessed 2026-11-28, confidence: **High**, tier: **Primary**; journal version [Management Science 71(5):4377–4395, 2025](https://doi.org/10.1287/mnsc.2022.00096), confidence: **High**, tier: **Primary**).

The static model has potential rider arrivals at density λ, realized demand **D(T, p)** decreasing in pickup time T and price p, driver supply **l(e)** increasing in expected hourly earnings e, and a matching technology that maps idle drivers to trips with a **backward-bending** completed-trip supply curve S(T) (non-monotonic in pickup time). WGCs arise on the decreasing branch where longer chases dominate the benefit of freeing idle capacity. An observable **slack** diagnostic is the ratio of idle to en-route drivers; empirically, supply rises with ETA when slack is above a threshold and falls below it, and performance metrics cliff when the system crosses that region (same sources).

**Key result for Hexfare:** surge (or any credible demand rationing) shifts the market off the WGC branch; uniform low prices under greedy dispatch can make WGC equilibria unavoidable at peaks. The published version explicitly ranks surge above pure matching tweaks for avoiding WGCs (Management Science abstract, same DOI).

**Implementable ideas:** (1) log **slack** and pickup ETA during simulator spikes; (2) rider demand shifter via price and wait in **D(T, p)**; (3) treat WGC as regime change (match rate and ETA collapse), not a smooth elasticity curve; (4) A/B **surge on vs off** during injected demand spikes.

---

## Banerjee, Riquelme, and Johari — queueing pricing (EC 2015)

This paper couples a matching queue with strategic drivers and passengers to compare **static** vs **threshold dynamic** pricing ([Banerjee et al., EC 2015 / SSRN 2568258](http://www.columbia.edu/~ww2040/8100F16/Riquelme-Johari-Banerjee.pdf), accessed 2026-11-28, confidence: **High**, tier: **Primary**).

Passengers enter if the shown fare is below a reservation value and are blocked if no driver is available; drivers enter based on longer-horizon expected wage rates. A canonical dynamic policy is **single-threshold**: low fare multiplier pₗ when available drivers exceed θ, else high multiplier pₕ > pₗ.

**Key results:** (1) Under broad conditions, optimal **throughput and revenue** under any dynamic policy cannot exceed the best **static** price (surprising vs industry practice). (2) Dynamic threshold pricing is **far more robust** when arrival rates and preferences are misspecified—it discovers a good static price by mixing high- and low-driver states.

**Implementable ideas:** Hexfare surge as **supply-conditioned tiered pricing** (θ, pₗ, pₕ) is academically defensible for robustness, not for beating a perfectly known static optimum. Passenger **immediate price sensitivity** and driver **slow supply response** justify EWMA-smoothed surge and hysteresis (actuator lag vs control loop).

---

## Garg and Nazerzadeh — driver-side surge incentives (Management Science 2022)

The paper studies **payment design**, not rider surge curves, in a two-state (surge / non-surge) continuous-time model ([Garg & Nazerzadeh, arXiv:1905.07544 / Management Science 68(5):3219–3235](https://arxiv.org/pdf/1905.07544), accessed 2026-11-28, confidence: **High**, tier: **Primary**).

**Multiplicative** driver pay w₂(τ) = m₂τ is generally **not incentive compatible** when surge periods differ in opportunity cost; **additive** w₂(τ) = m₁τ + a₂ approximates the IC mechanism and matches Uber’s shift toward additive driver surge.

**Implementable ideas:** For Hexfare’s simulator, if driver incentives respond to surge, prefer **additive cell bonuses** on top of base time-rate rather than scaling all trip components; keep surge episodes **short** relative to non-surge (model assumption in their numerics).

---

## Xu et al. — DiDi learning + planning dispatch (KDD 2018)

Dispatch is a **sequential decision problem**: offline learning builds a spatiotemporal **value function** over (time, region) states; online, each driver–order pair gets weight ρᵢⱼ combining immediate reward and future value; a **bipartite assignment** maximizes total ρ ([KDD ’18, DOI 10.1145/3219819.3219824](https://doi.org/10.1145/3219819.3219824), accessed 2026-11-28, confidence: **High**, tier: **Primary**; secondary deployment note [Leiphone summary of DiDi KDD 2018](https://www.leiphone.com/category/ai/7ZbAz8REosn3L8kT.html), confidence: **Medium**, tier: **Established**).

Production narrative reports **~2 s dispatch windows** and Hungarian (Kuhn–Munkres) matching on the batch (Leiphone, Medium confidence).

**Implementable ideas:** Hexfare **batch matcher** cost matrix = negative pickup ETA plus optional lightweight “future value” term (e.g., drop-off cell demand EWMA); skip full RL. Batching window anchored to **1–2 s** is industry-aligned.

---

## Tang et al. — CVNet multi-driver dispatch (KDD 2019)

Extends Xu et al. with a **Semi-MDP** and **Cerebellar Value Networks** for ρᵢⱼ; still solves a constrained bipartite assignment each window ([KDD ’19, DOI 10.1145/3292500.3330724](https://doi.org/10.1145/3292500.3330724) / [arXiv:2106.04493](https://arxiv.org/abs/2106.04493), accessed 2026-11-28, confidence: **High**, tier: **Primary**).

Baselines include **myopic negative-distance** batch matching—the closest pure-algorithm analogue to Hexfare’s greedy matcher.

**Implementable ideas:** Report greedy vs CVNet-style lookahead **only** if Hexfare adds a tabular or learned V(cell, time); otherwise benchmark **negative ETA vs negative ETA + constant γ·V**.

---

## Classical assignment algorithms

**Kuhn (1955)** and **Munkres (1957)** formalize the linear assignment problem (LAP) as minimum-cost perfect matching in bipartite graphs ([Kuhn, Naval Research Logistics 1955](https://doi.org/10.1002/nav.3800020204); [Munkres, Journal of the Society for Industrial and Applied Mathematics 1957](https://doi.org/10.1137/0105003), accessed 2026-11-28, confidence: **High**, tier: **Primary**).

**Jonker and Volgenant (1987)** give **LAPJV**, a shortest-augmenting-path LAP solver widely used in practice ([Computing 38:325–340](https://doi.org/10.1007/BF02278710), accessed 2026-11-28, confidence: **High**, tier: **Primary**).

**Bertsekas (1988, 1992)** proposes the **auction algorithm**: objects carry prices, agents bid for best net reward, ε-scaling gives O(NA log(NC)) sequential complexity—attractive for parallel and sparse structures ([Annals of Operations Research 14:105–123, 1988](https://doi.org/10.1007/bf02186476); tutorial [Interfaces 1992](https://web.mit.edu/dimitrib/www/Auction_Interfaces_Published.pdf), accessed 2026-11-28, confidence: **High**, tier: **Primary**).

---

## SciPy `linear_sum_assignment` — implementation and GIL

At commit **`04feaa6b7a0f8ac46d857c35e16b33efb049d6ba`** of [scipy/scipy](https://github.com/scipy/scipy) (verified 2026-11-28, confidence: **High**, tier: **Primary**):

- Python entry: `scipy/optimize/_lsapmodule.c` (there is no separate `_lsap.py`; the public API is re-exported from `scipy.optimize`).
- Core solver: `scipy/optimize/rectangular_lsap/rectangular_lsap.cpp` implements the **shortest augmenting path** rectangular LAP per **Crouse (IEEE TAES 2016)**—not a literal LAPJV port.
- Docstring in `_lsapmodule.c` calls it a “modified Jonker–Volgenant algorithm with no initialization” while citing Crouse—a documentation nuance, not an algorithmic identity.
- **`Py_BEGIN_ALLOW_THREADS` / `Py_END_ALLOW_THREADS`** wrap `solve_rectangular_linear_sum_assignment` — the **C++ solve releases the GIL** (lines 85–90, `_lsapmodule.c`).
- Module declares free-threaded / GIL-not-used metadata on supported builds (`Py_mod_gil, Py_MOD_GIL_NOT_USED`).

**Benchmarks** on this machine (`uv run --python 3.15 --with scipy`, dense `float64`, square costs, min of 5 runs): 50→~0.03 ms; 200→~0.65 ms; 500→~4.7 ms; 1000→~25 ms; 2000→~129 ms (accessed 2026-11-28, confidence: **Medium**, tier: **Primary** for code; **Low** for hardware generalization).

**Implementable ideas:** For batch sizes **50–500**, LSA is negligible vs Python/H3 overhead; at **2000×2000**, a single solve is ~0.1–0.15 s—still fine for a 2 s window but worth profiling if batches are frequent. **Prefer `ThreadPoolExecutor`** over process pools for solves only; matrix **construction** still holds the GIL unless offloaded.

**Solver choice:** Stay on **SciPy LSA** (BSD) for Hexfare’s pure-Python constraint unless benchmarks show auction/LAPJV wins after overhead; Bertsekas auction is a future option for **sparse** rider–driver graphs with bounded candidate edges per node.

---

## Batching vs greedy — theory (Ashlagi et al.)

**Maximum Weight Online Matching with Deadlines** (Ashlagi, Burq, Dutta, Jaillet, Saberi, Sholley, [arXiv:1808.03526](https://arxiv.org/abs/1808.03526), accessed 2026-11-28, confidence: **High**, tier: **Primary**) models agents with patience **d**; matching weights can be arbitrary (ride-hailing pickup disutility fits).

Policies include **greedy-to-best-neighbor**, **Patient** (wait until critical), and **Batching(k)** (maximum-weight matching every k steps). With random arrivals, batching every **(d+1)** periods achieves ~**0.279** competitive ratio; greedy can be preferable under scarcity; Patient helps with **stochastic** departures.

**Matching in Dynamic Imbalanced Markets** ([Ashlagi et al., extended working paper](https://web.stanford.edu/~iashlagi/papers/Matching_in_Dynamic_Imbalanced_Markets.pdf), accessed 2026-11-28, confidence: **Medium**, tier: **Primary**) studies when greedy matching on arrival sacrifices future matches—relevant when supply is thin.

**Ride-hailing-specific batch interval** work uses RL to adapt matching delay to supply/demand ([Optimizing matching time intervals…](https://par.nsf.gov/servlets/purl/10328516), accessed 2026-11-28, confidence: **Medium**, tier: **Primary**): adaptive delay trades **queue wait** vs **better global matching**—supports state-dependent batch length, not a single universal constant.

**Expected Hexfare effects:** Batched **1–2 s** windows should **lower mean pickup ETA** and raise **match quality** when many drivers compete for overlapping requests; **greedy** should win on **request-to-first-assignment latency** and under **severe supply shortage** (Ashlagi scarcity logic). Patience `d` in simulator should map to rider cancel threshold.

---

## Spatial smoothing and hysteresis (surge maps)

**Uber H3** motivates hexagonal buckets and neighbor smoothing for dispatch and surge ([Uber Engineering H3 blog](https://www.uber.com/us/en/blog/h3/), accessed 2026-11-28, confidence: **High**, tier: **Established**).

**Lee et al.** empirically show **positive spatial dependence of zone prices**—platforms smooth surge across neighbors, not only local shortage ([Lee et al., SSRN working paper](https://cbw.sh/publications/lee_ssrn18.pdf), accessed 2026-11-28, confidence: **Medium**, tier: **Primary**).

Engineering control-loop accounts describe **EWMA**, **hysteresis**, **per-step rate limits**, and **k-neighbor pooling** to prevent oscillation when driver repositioning lags repricing ([system-design synthesis articles](https://sde2ai.com/practice/dynamicpricing), confidence: **Low–Medium**, tier: **Low**—use for mechanism naming, not quantitative targets).

**Xu et al. 2026 (driver surge maps)** optimizes zone bonuses with **spatial smoothness** and marginal analysis tied to downstream matching LP ([arXiv:2611.32001](https://arxiv.org/abs/2611.32001), accessed 2026-11-28, confidence: **High**, tier: **Primary**) — newest academic treatment of **k-ring-style** smooth incentives.

---

## Newest work (2024–2026) — **marked newest**

| Year | Paper | What is new relative to classics |
| --- | --- | --- |
| **2026 (newest)** | [Xu et al., Driver Surge Maps…](https://arxiv.org/abs/2611.32001) | Joint **bonus map + matching LP**; formal **spatial smoothness** in driver incentives; **ISA** for real-time updates. |
| **2025** | [Castillo, Knoepfle, Weyl, Management Science](https://doi.org/10.1287/mnsc.2022.00096) | Journal-grade **WGC + surge vs matching** comparison; supersedes EC 2017 abstract length. |
| **2025** | [Xu & Yan, Dispatching and Pricing in Two-Sided Spatial Queues](https://arxiv.org/abs/2507.17983) (revised 2026) | Joint MDP for **zigzag dispatch + dynamic per-km price**; cites WGC; closed-form dispatch structure. |
| **2025** | [Li et al., Mean-field ride-hailing](https://arxiv.org/abs/2504.02346) | **Two-radius** nearest-neighbor dispatch removes WGC equilibria without pricing alone. |
| **2024** | [Mulay et al., Rider strategic behavior](https://arxiv.org/abs/2408.04272) | **Rider relocation** out of surge zones reshapes spatial demand—complicates per-cell elasticity. |
| **2024** | [D2SN end-to-end dispatch](https://arxiv.org/abs/2408.10479) | Single-stage RL dispatch vs two-stage heuristics; industrial scale claims. |

Nothing in 2024–2026 obviates Hexfare’s minimal **per-cell imbalance surge + Hungarian batch**; the frontier is **joint pricing, dispatch, repositioning, and learning**.

---

## Per-source reference table

| Source | What it shows | Idea worth borrowing | Licence / terms | Where in Hexfare |
| --- | --- | --- | --- | --- |
| Castillo EC’17 / MS 2025 | WGC theory, slack, surge rationing | Demand **D(T,p)**; WGC experiment metrics | Cite; NBER/INFORMS | `sim/world.py`, `core/surge.py`, `bench/` |
| Banerjee EC’15 | Threshold vs static queueing pricing | **(θ, pₗ, pₕ)** robust surge tiers | Cite; SSRN | `core/surge.py` |
| Garg & Nazerzadeh MS’22 | Driver IC surge pay | Additive driver bonus vs multiplicative | Cite; arXiv/INFORMS | `sim/world.py` (driver pay) |
| Xu KDD’18 | Value + bipartite batch | **ρᵢⱼ = rᵢⱼ + γV**; 2 s batch idiom | Cite; ACM | `core/batch.py` |
| Tang KDD’19 | Deep V for ρᵢⱼ | Myopic **−distance** baseline | Cite; ACM/arXiv | `bench/` baselines |
| Ashlagi et al. arXiv’18 | Batching theory | Window ~ patience; Patient policy | Cite | `core/batch.py`, `core/matcher.py` |
| Li et al. arXiv’25 | Two-radius dispatch | **Max dispatch radius** as WGC fix | Cite | `core/matcher.py` (greedy disk cap) |
| Lee SSRN | Spatial price spillover | **k-ring price smoothing** | Cite | `core/surge.py`, `sim/invariants.py` |
| Xu et al. arXiv’2611.32001 | Surge map smoothness | Smooth bonuses, not spot cells | Cite | `core/surge.py` |
| Uber H3 blog | Hex buckets | H3 for supply/demand | Cite; Uber blog | H3 map layer |
| Kuhn / Munkres / JV / Bertsekas | LAP algorithms | Assignment baseline literacy | Cite | `core/batch.py` |
| SciPy `04feaa6b…` | Crouse SAP + **GIL release** | **Default LAP solver** | **BSD** (verified) | `core/batch.py` |
| D2SN / Xu&Yan’25 / Mulay’24 | 2024–26 extensions | Roadmap, not v1 scope | Cite | `docs/DESIGN.md` |

---

## Recommendations

### Surge formula (minimal, defensible)

Per H3 cell *c* at tick t:

1. **Signals (EWMA):** demand D̂_c from rider request rate; supply Ŝ_c from idle + imminent-free drivers (Garg/driver map logic optional).
2. **Raw imbalance:** z_c = (D̂_c + ε) / (Ŝ_c + ε), ε ≈ 0.05–0.2 trips-equiv to avoid divide-by-zero.
3. **Spatial smooth:** z̃_c = mean of z over **grid_disk(c, k)** with **k ∈ {1, 2}** (Lee/H3 neighbor pooling).
4. **Raw multiplier:** m_raw = 1 + β · max(0, z̃_c − z_dead), with **z_dead ∈ [1.05, 1.2]**, **β ∈ [0.4, 1.2]**.
5. **Hysteresis:** raise multiplier if z̃_c > z_hi (**~1.15–1.25**); lower only if z̃_c < z_lo (**~0.95–1.05**, z_lo < z_hi).
6. **Rate limit + cap:** |Δm| ≤ **0.25–0.5** per update; **m ∈ [1.0, 3.0]** (Garg notes surge 1.1–3× in practice).
7. **Banerjee layer (optional):** if idle drivers in cell < θ, snap toward pₕ tier.

**WGC reproduction parameters:** inject λ spike with **greedy first-dispatch**; **surge off** → track **slack** (idle/en-route) falling through Castillo threshold and **pickup ETA** entering backward-bending region; **surge on** → demand throttled before slack collapse. Simulator should expose **ε_TI** fit as sensitivity knob (Castillo calibration: threshold on slack/ETA interaction, not a single universal constant).

### Rider elasticity

Castillo: **D(T,p)** decreasing, bounded by λ; combine logit-style acceptance:

P(request) = σ(α₀ − α_p·p_eff − α_T·T_est) with **α_p, α_T > 0**, cap at λ.

Banerjee: abandon if price > reservation draw—use **uniform or lognormal** reservation price per rider in `sim/world.py`.

### Driver repositioning

**Short horizon:** if adjacent cell multiplier exceeds home cell by **δ ≥ 0.15–0.3** and driver idle ≥ **t_min** (30–120 s sim time), step to neighbor with highest **m · expected demand** (Lee spillover).

**Li et al. 2025:** cap greedy pickup radius (**two-radius** idea)—align with Hexfare greedy **grid_disk by ETA** cap to block extreme chases when surge is off.

### Batching window

- **Default 1.5–2.0 s** (DiDi KDD 2018 deployment narrative, Medium confidence).
- **Shorten to ~0.5–1 s** when Ŝ/ D̂ < 0.7 (scarcity); **lengthen toward 2 s** when balanced (Ashlagi / PAR NSF adaptive-delay logic).
- Rider patience **d** ≥ 2× batch window in sim ticks to avoid artificial timeouts.

### Solver / GIL

Use **`scipy.optimize.linear_sum_assignment`** on **minimize pickup ETA** costs (maximize = negate). **GIL is released during solve** → threads OK; profile end-to-end. At n≤1000, solve ≪ batch window.

### Experiment designs

**WGC (surge off vs on):** step λ ×3 for 10–15 min sim; fixed driver count; greedy matcher; measure slack, p95 pickup ETA, completed trips, unserved requests, mean m.

**Greedy vs batched:** same spike + steady state; metrics below; record LSA milliseconds per batch.

### Metrics to report

| Category | Metrics |
| --- | --- |
| Matching | Match rate, unserved/blocked rate, cancel rate |
| Latency | Pickup ETA p50/p95, request-to-assign latency, batch queue age |
| WGC | Slack (idle/en-route), supply vs ETA non-monotonicity flag |
| Surge | m distribution, time above 1.5×, spatial gradient of m |
| Economics | Trips/driver-hour, sim revenue, rider acceptance rate |
| System | LSA wall time, batch size, window length |

---

## Risks

1. **Literature conflict on dynamic pricing:** Banerjee shows dynamic thresholds do not beat optimal static throughput; Castillo shows **without** dynamic rationing WGC can dominate—Hexfare must pick objective (**stability vs max throughput**).
2. **Scalar surge may be insufficient:** Li (2025) and Castillo (2025) show **dispatch radius** and matching edits also affect WGC—surge-only A/B may under-explain failures.
3. **2000×2000 LAP cost** (~0.13 s) can dominate if batching runs every tick on full metro graphs—shard batches per H3 partition.
4. **Smoothed surge hides localized spikes** (Lee tradeoff)—too much k-ring damping delays real shortage signals.
5. **Rider strategic relocation** (Mulay 2024) is not modeled in simple per-cell EWMA—elasticity fits may drift.

---

## Conflicts and gaps

**Conflicts noted:**

- **Dynamic vs static pricing efficacy:** [Banerjee EC’15](http://www.columbia.edu/~ww2040/8100F16/Riquelme-Johari-Banerjee.pdf) vs [Castillo MS 2025](https://doi.org/10.1287/mnsc.2022.00096)—likely difference: Banerjee optimizes long-run throughput in a queueing steady state; Castillo focuses on **matching collapse** under greedy dispatch at insufficient prices. Hexfare should cite both and test WGC separately from throughput.
- **SciPy doc vs code:** docstring names Jonker–Volgenant; implementation is **Crouse 2016 SAP** ([`rectangular_lsap.cpp`](https://github.com/scipy/scipy/blob/04feaa6b7a0f8ac46d857c35e16b33efb049d6ba/scipy/optimize/rectangular_lsap/rectangular_lsap.cpp)).
- **WGC vs dispatch-only fixes:** Castillo MS 2025 ranks surge above matching tweaks; Li 2025 claims **two-radius** dispatch alone can remove bad equilibria—Hexfare can run **three-way** tests.

**Gaps:**

- No sources found for a **single published closed form** tying H3 **k-ring**, **EWMA half-life**, and **hysteresis** to calibrated Uber surge—recommendation synthesizes Lee, H3 blog, and control-loop engineering posts (Low–Medium confidence on numeric ranges).
- **Primary PDF** for Xu KDD 2018 not fetched (ACM paywall); batch interval **2 s** relies on secondary DiDi write-up (Medium confidence).
- **Bertsekas auction** not benchmarked against SciPy on Hexfare hardware for sparse graphs—recommendation is qualitative.
- Hexfare **application code** (`core/`, `sim/`) not present in repo at research time—`Where in Hexfare` maps to planned layout only.

> Conflicts noted: see above. Gaps: numeric surge tuning; Xu PDF; auction benchmarks; repo implementation pending.