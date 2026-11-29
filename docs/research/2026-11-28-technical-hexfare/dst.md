# Deterministic Simulation Testing and the Sans-IO Pattern (Python)

**Axis:** Deterministic simulation testing and the sans-IO pattern, applied to Python.  
**Access date for citations:** 2026-11-28 unless noted.

## Summary prose

Hexfare’s architecture goal—a pure-Python matching core with events in and effects out, runnable both under a discrete-event simulator and under real `asyncio` WebSocket I/O—matches a mature line of practice in distributed systems, but the portable part is the **separation of protocol logic from I/O and time**, not any single Rust or Go framework. The author’s prior Go simulator under `SeedKV sim/` (documented as seedkv lineage in `ACKNOWLEDGEMENTS.md` (SeedKV `ACKNOWLEDGEMENTS.md`)) already encodes the pieces Hexfare needs: a min-heap event loop keyed by `(virtual_time, insertion_seq)`, purpose-split RNG streams via splitmix-seeded PCG, swarm masks that subset fault classes per seed, FoundationDB-style BUGGIFY, TigerBeetle-style liveness phase, SHA-256 trace hashing, ddmin over fault **tokens**, and a planted-bug corpus with build-tag mutants. That design ports cleanly to `sim/world.py` and siblings if Python’s nondeterminism foot-guns are treated as policy, not accidents.

The **sans-IO** pattern in Python is well documented as moving bytes/state machines without sockets or clocks ([sans-io.readthedocs.io](https://sans-io.readthedocs.io/) (accessed 2026-11-28, confidence: High, tier: Established); Cory Benfield’s PyCon US 2016 talk is linked from that site). Reference implementations expose **events** (inbound) and **effects** or writer callbacks (outbound): `h11`’s `Connection` consumes `Event` subclasses and emits wire bytes via internal writers ([`h11/_connection.py`](https://github.com/python-hyper/h11/blob/62c5068c971579d61fa1b55373390e12f25fd856/h11/_connection.py) at commit `62c5068c971579d61fa1b55373390e12f25fd856`, MIT (verified in `LICENSE.txt`)); `websockets`’s `Protocol` yields `Event` values from `events_received` and accepts frames without doing socket I/O ([`src/websockets/protocol.py`](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/protocol.py) at `dfd37f0717e03b854e5bd584f96b2954ffd6f733`, BSD-3-Clause (verified in `LICENSE`)). Hexfare should mirror this at the ride-matching layer: `core/events.py` defines immutable inbound events; the core returns a tuple or generator of **effects** (`SendWs`, `ScheduleTimer`, `EmitMatch`, `ReadH3`, …) that only the host interprets—`sim/world.py` for virtual time and `server/shard.py` for `asyncio`.

**FoundationDB** simulation popularized cooperative `buggify()`: each source line may **activate** a site with *P = 0.25* on first touch, then **fire** on subsequent calls at activated sites with *P = 0.25* ([`flow/include/flow/Buggify.h`](https://github.com/apple/foundationdb/blob/58f80b14ae6dc8a431585ecf76671892c67a35c9/flow/include/flow/Buggify.h), commit `58f80b14ae6dc8a431585ecf76671892c67a35c9`, Apache-2.0 (verified in repo `LICENSE`)). The author’s Go port narrows this to string **sites** and a dedicated `streamBuggify` RNG (`sim/buggify.go` (SeedKV `sim/buggify.go`)). Hexfare should keep the same probabilities and disable BUGGIFY during the liveness phase, matching both FDB and the Go port.

**TigerBeetle VOPR** supplies the **fault atlas** (cap disk corruption so a quorum retains good data) and **liveness mode**: heal partitions, restart core replicas, disable storage faults, zero crash probabilities, then demand convergence ([`src/vopr.zig`](https://github.com/tigerbeetle/tigerbeetle/blob/0aeb306561365e21b97775c729bfc439f6c16d72/src/vopr.zig) `transition_to_liveness_mode`, commit `0aeb306561365e21b97775c729bfc439f6c16d72`, Apache-2.0 (verified)). For Hexfare, the atlas becomes “at most *f* shards may experience sticky GPS drop or hostile clock skew,” and liveness mode means: no message loss, no shard kills, symmetric network, then invariants on “every pending rider eventually matched or explicitly cancelled” and surge smoothness still hold.

**Swarm testing** (Groce, Alex, Groce, Alan; “Swarm Testing”; ISSTA 2012) motivates drawing a **random subset** of fault classes per seed instead of always-on chaos (`sim/swarm.go` (SeedKV `sim/swarm.go`), paper cited in `ACKNOWLEDGEMENTS.md` (SeedKV `ACKNOWLEDGEMENTS.md`)). The Go simulator uses `drawMask`: each class on with *p = 0.5*, and seed `% 10 == 0` runs fault-free as a baseline. Hexfare’s `sim/swarm.py` should define ride-specific bits: `GpsDrop`, `GpsJitter`, `MsgDelay`, `MsgLoss`, `ShardKill`, `ClockSkew`, `Dup`, `Clog`, plus workload flags (high rider churn, surge demand spike).

**ddmin** (Zeller & Hildebrandt; “Simplifying and Isolating Failure-Inducing Input”; TSE 2002) is applied in `sim/minimize.go` (SeedKV `sim/minimize.go`) to the **ordered list of `FaultToken` records** in the schedule JSON—not to arbitrary logs. Tests always call `Replay(schedule)` so removing a token only removes its causal events. A second pass turns off individual swarm bits; a third truncates the fault window to `failure_at + 10%`. Hexfare should minimize the same artifact: `schedule.json` with seed, options, and tokens; optional fourth pass for workload script steps if the sim generates scripted rider/driver arrivals separately.

The **trace hash** in the Go port is SHA-256 over every canonical trace **line** (time prefix + event description), newline-terminated (`sim/trace.go` (SeedKV `sim/trace.go`)). Structured `TraceEvent` JSON is optional and does not affect the hash when `Trace` is off. Hexfare should hash the same string form for `Message`/`Effect` stringifications used in the trace, and treat hash equality as the determinism contract (see `sim/simtest/simtest.go` (SeedKV `sim/simtest/simtest.go`) `AssertDeterministic`).

For **keeping the core deterministic in Python**, ban: `time.time`, `time.monotonic`, `datetime.now`, `asyncio` imports inside `core/`, module-level `random`/`os.urandom`, threading, `hash()` of strings across processes without fixed `PYTHONHASHSEED`, unordered iteration over `set`/`dict` keys where order affects emissions, and non-associative float aggregates in matching scores. Enforce with: (1) `ruff`/`lint` forbidden imports in `core/`; (2) `ast` test that `core` has no I/O/stdlib time; (3) CI `AssertDeterministic` on N seeds; (4) document that production runs with `PYTHONHASHSEED=0` or uses only integer/tuple keys in ordered structures. Python 3.7+ preserves insertion order in `dict`, but **string hash randomization** still differs across processes unless `PYTHONHASHSEED` is fixed (Python docs; confidence: High, tier: Primary).

Driving the **same core from asyncio** without divergence requires an **effects interpreter** in `server/shard.py`: on each WebSocket message, decode to an `Event`, call `core.handle(state, event) -> effects`, then for each effect dispatch (`send_json`, `call_later` with loop time only at the boundary, H3 reads via injected `H3Gateway`). The simulator’s `nodeEnv` implements the same effect interface with virtual `push()` for timers and delayed delivers. Neither host may call into the core between effects without replaying the same ordered event stream.

**Hypothesis** (`RuleBasedStateMachine`, `@invariant`, `Bundle`) ([`hypothesis/src/hypothesis/stateful.py`](https://github.com/HypothesisWorks/hypothesis/blob/7a8efed943070639af38697e0030c16791fd354d/hypothesis/src/hypothesis/stateful.py), commit `7a8efed943070639af38697e0030c16791fd354d`, MPL-2.0 (verified)) fits as an optional outer loop: `@given(seeds=st.integers())` or a state machine whose rules call `sim.run(seed)` and assert invariants, while the **authoritative** sweep remains the 1000+ seed CLI for speed and ddmin artifacts. Hypothesis shrinkage is complementary to ddmin on tokens, not a substitute.

**Python DST frameworks (2024–2026):** Several asyncio-first libraries claim FoundationDB/VOPR lineage. By PyPI version as of 2026-11-28: **simloom** 0.5.0 (Apache-2.0) is the newest feature-heavy entry ([PyPI simloom](https://pypi.org/project/simloom/0.5.0/) (accessed 2026-11-28, confidence: Medium, tier: Primary)); **detloop** 0.1.0 and **detangle** 0.1.0 are earlier alphas (coordinator check 2026-11-28: `askew-dst`, also named here originally, returns 404 on PyPI and is dropped). They swap or control the event loop rather than hosting a sans-IO domain core Hexfare already plans. **Antithesis**’s Python SDK (December 2024) integrates with a proprietary hypervisor, not an in-process discrete-event world ([Antithesis Python SDK](https://antithesis.com/docs/reference/sdk/python/) (accessed 2026-11-28, confidence: High, tier: Primary)). **Turmoil** and **madsim** are Rust-only (no Python port found). **Recommendation:** build Hexfare’s discrete-event `sim/` on the Go port, optionally borrow API ideas from simloom’s determinism boundary docs, but do not depend on loop-replacement frameworks for the matching core—that would duplicate the sans-IO split.

**Concrete Hexfare sim design (research goal 1):** `Schedule` = `{seed, options, tokens}`; `World.run()` pops heap until `evEnd`; actors are shard replicas plus synthetic rider/driver clients; faults from tokens and continuous PPM knobs gated by swarm mask; checkers in `sim/invariants.py` run `after_event` (cheap: no double-book, radius) and `at_end` (surge smoothness, liveness). STORM cap like Go: 5M events / 500k queue. Replay CLI reads `schedule.json`; minimize writes `min.json`. Planted bugs in `sim/bugs.py` via env var or `HEXFARE_BUG=B07` import hook (Python lacks Go build tags; use explicit mutant modules or `if os.environ.get("HEXFARE_BUG")` guarded blocks stripped in release checks).

> **Conflicts noted:** Antithesis and simloom claim byte-identical replay across machines; detloop’s docs state byte-identical traces across Python **versions** are not promised. Hexfare should scope its determinism guarantee to fixed Python 3.15 + fixed dependency versions + fixed `PYTHONHASHSEED`.  
> **Gaps:** No sources found for a maintained Python library that combines discrete-event distributed sim, ddmin on fault schedules, and planted-bug corpora in one package—closest is the author’s Go code. Will Wilson’s FoundationDB simulation talk was not re-fetched verbatim; FDB `Buggify.h` and flow README supply primary activation semantics.

---

## Per-source table

| Source | What it does | Idea worth borrowing | Licence (verified) | Where in Hexfare |
|--------|----------------|----------------------|--------------------|------------------|
| `SeedKV sim/` (seedkv lineage) | Discrete-event world, heap, swarm, ddmin, trace hash, BUGGIFY | Direct port map | (author code) | `sim/*.py`, `tests/` |
| TigerBeetle `src/vopr.zig` @ `0aeb306…` | VSR cluster sim, storage fault atlas, liveness transition | Liveness phase; cap permanent faults to minority | Apache-2.0 | `sim/world.py` `enter_liveness`, `sim/faults.py` atlas |
| FoundationDB `flow/Buggify.h` @ `58f80b14…` | Cooperative random faults at source lines | p=0.25 activate/fire; `streamBuggify` | Apache-2.0 | `sim/buggify.py`, guarded hooks in `core/` |
| Groce et al., ISSTA 2012 (swarm) | Subset fault configs per test | `draw_mask(seed)` per class p=0.5 | (paper) | `sim/swarm.py` |
| Zeller & Hildebrandt, TSE 2002 (ddmin) | Minimize failure-inducing input | ddmin on `FaultToken` list | (paper) | `sim/minimize.py` |
| `dkv/internal/bugs/bugs.go` + `docs/BUGS.md` | Planted corpus, hunt table, `Needs` swarm classes | Registry + hunt CLI + 3-of-3 replay | (author code) | `sim/bugs.py`, `docs/DESIGN.md` |
| `sim/simtest/simtest.go` | Double-run hash equality | `tests/test_determinism.py` | (author code) | `tests/` |
| h11 @ `62c5068…` | HTTP/1.1 state machine, events, no I/O | Event types + `Connection` driver pattern | MIT | `core/events.py` shape |
| websockets `protocol.py` @ `dfd37f07…` | WebSocket framing sans I/O | Split protocol vs socket adapter | BSD-3-Clause | `server/shard.py` + core |
| [sans-io.readthedocs.io](https://sans-io.readthedocs.io/) | Pattern rationale | Document Hexfare core as sans-IO | (CC-BY site) | `docs/DESIGN.md` |
| Hypothesis `stateful.py` @ `7a8efed…` | Rule-based machines, invariants | Optional fuzz wrapper around seeds | MPL-2.0 | `tests/` (optional) |
| simloom 0.5.0 PyPI | Asyncio DST, seeds, shrink | Boundary-doc pattern for banned APIs | Apache-2.0 | CI docs only (not core dep) |
| detloop 0.1.0 PyPI | Asyncio DST, linearizability | Honest “cannot prove correctness” wording | (see PyPI) | `docs/DESIGN.md` risks |
| Antithesis Python SDK (2024-12) | Hypervisor-guided properties | `always`/`sometimes` naming for invariants | (commercial + OSS SDK) | Out of scope unless later |

---

## SeedKV → Hexfare port map

| Go file / concept | Python module | What changes |
|-------------------|-----------------|--------------|
| `sim/world.go` event heap `(at, seq)` | `sim/world.py` | Same ordering; kinds: `TICK`, `DELIVER`, `FAULT`, `RESTART`, `PHASE`, `END`, plus `GPS_TICK` if GPS sampled on schedule |
| `sim/rand.go` `stream(seed, purpose)` | `sim/rng.py` | `random.Random` or `numpy.random.Generator` with splitmix; purposes: schedule, net, gps, workload, buggify, clock, swarm, per-shard `SHARD_BASE + id` |
| `sim/schedule.go` `FaultToken`, `Generate` | `sim/faults.py` | Tokens: `ShardKill`, `GpsDrop`, `GpsJitter`, `MsgLoss`, `MsgDelay`, `ClockSkew`, `Heal`; drop disk/EIO/misdirect unless persistence added later |
| `sim/swarm.go` `SwarmMask`, `drawMask` | `sim/swarm.py` | Ride-specific class bits; keep seed `% 10 == 0` baseline |
| `sim/buggify.go` | `sim/buggify.py` | Pass `SimEnv`; off when `world.liveness` or `swarm == 0` |
| `sim/trace.go` SHA-256 lines | `sim/trace.py` | Hash effect/event `__str__` only if stable; ring 2000 lines |
| `sim/minimize.go` ddmin on tokens | `sim/minimize.py` | Same 3 passes; minimizer input = `Schedule.tokens` JSON |
| `sim/sim.go` `Env`, `Process` | `sim/env.py`, adapters | `Process` → shard driver + client bots; `Env.send`, `Env.now` with drift |
| `check/*` Ghost/Lin | `sim/invariants.py` | Hexfare: `NO_DOUBLE_BOOK`, `NO_DOUBLE_MATCH`, `RADIUS`, `SURGE_BOUND`, `LIVE` |
| `internal/bugs` build tags | `sim/bugs.py` | Env-gated mutants or subpackages `bugs/b07.py` imported in hunt |
| STORM `maxEvents` | `sim/world.py` | Same caps; checker code `STORM` |
| `enterLiveness` | `sim/world.py` | Heal net; stop shard kills; clear loss PPM; restart down shards |
| `sim/disk/fs.go` | (defer) | Omit until durable shard state; in-memory state only v1 |
| `cmd/seedkv-sim` CLI | `python -m sim` or `hexfare-sim` | `run`, `sweep`, `replay`, `minimize`, `bugs` |

---

## Recommendations

**Architecture.** Keep `core/` strictly sans-IO: pure functions over immutable events and a frozen or copy-on-write state; all time, RNG, and I/O via effects or injected ports passed from the host. Mirror h11/websockets: one module for event/effect types, one for the state machine, zero sockets.

**Simulator.** Port the Go `World` loop first with a toy counter test (`sim/simtest` equivalent) before wiring real matching. Use purpose-split RNG so ddmin on tokens does not reshuffle unrelated draws. Persist failing `schedule.json` and `trace hash` on every invariant break.

**Production asyncio.** Implement `EffectRunner` in `server/shard.py` with a single entry `dispatch(ws_msg)` that matches the sim’s order of core calls. Map `ScheduleTimer` to `loop.call_at` only in the runner; core emits logical deadlines in virtual or wall time as integers, never calls asyncio.

**Testing cadence.** Run cheap invariants every event (`NO_DOUBLE_BOOK`, `RADIUS`); run surge smoothness and global counts at `at_end` and after liveness. Swarm 1000+ seeds nightly; `bugs` hunt with budget per mutant. Determinism self-test: two replays + collision check on hashes for seeds 1..N (from `simtest`).

**Hypothesis (optional).** Wrap `sim.run(seed)` in `@given(st.integers(min_value=1))` for local dev; keep CI on fixed seed files for reproducible artifacts.

**Lint/test enforcement.** Forbidden import list for `core/`; grep for `time.`, `asyncio`, `random.`; run sim with `PYTHONHASHSEED=0` in CI.

### Candidate planted-bug corpus (8–10)

| ID | Description (mutant behavior) | Invariant / checker expected to catch |
|----|------------------------------|--------------------------------------|
| B01 | Acknowledge match before shard state commit | `NO_DOUBLE_MATCH` or `NO_DOUBLE_BOOK` after `ShardKill` |
| B02 | Skip H3 parent check; match adjacent cell outside radius | `RADIUS` |
| B03 | Re-offer accepted ride on duplicate WS message | `NO_DOUBLE_BOOK` |
| B04 | Driver assigned to two concurrent trips (missing release) | `NO_DOUBLE_BOOK` |
| B05 | Surge multiplier exceeds configured ceiling after jitter | `SURGE_BOUND` |
| B06 | Surge changes > Δ without smoothing window | `SURGE_SMOOTH` |
| B07 | GPS dropout not applied; stale cell used | `RADIUS` or `LIVE` under `GpsDrop` |
| B08 | Clock skew causes premature offer expiry | `LIVE` (rider unmatched after liveness) |
| B09 | BUGGIFY site disables radius check when active | `RADIUS` |
| B10 | Shard restart loses in-flight trip lock | `NO_DOUBLE_BOOK` or `NO_DOUBLE_MATCH` |

Register each in `sim/bugs.py` with `needs: list[str]` swarm classes (pattern from `bugs.go`).

---

## Risks

1. **Asyncio divergence.** If `server/shard.py` batches effects differently than `sim/world.py` (coalescing timers, reordering WS sends), seeds will not reproduce production bugs. Mitigation: shared `run_effects(effects, host)` function used by both hosts.

2. **Python nondeterminism leaks.** Float scoring, `set` iteration in tie-break, forgotten `PYTHONHASHSEED`, or a `datetime.now()` in logging inside `core` will corrupt trace hashes. Mitigation: strict core lint, integer-only matching keys, determinism test in CI.

3. **Framework temptation.** Adopting simloom/detloop as the **core** host would fight the sans-IO design and duplicate fault models. Mitigation: simloom as optional benchmark reference only.

4. **Planted-bug false positives.** STORM or flaky `LIVE` may mask corpus signal (seen in seedkv `docs/BUGS.md` for B01/B05/B06 DIRTY controls). Mitigation: control run per bug; require checker code match + 3-of-3 replay.

5. **Scope creep on faults.** Full FoundationDB disk fault model is unnecessary for v1 ride matching; adding it late may tempt shared code paths that break determinism. Mitigation: defer `sim/disk` until persistent shard state lands.

---

## Conflicts and Gaps

- **Conflict:** Loop-replacement DST tools (simloom, detangle) assert end-to-end asyncio determinism; Hexfare asserts determinism of the **sans-IO core + discrete-event sim**. Those are compatible only if the asyncio layer is a thin, tested interpreter.

- **Conflict:** Antithesis randomness is platform-driven; Hexfare seeds are local and replayable. Do not mix without an adapter.

- **Gap:** No sources found for Python 3.15-specific determinism notes beyond general CPython behavior; treat 3.15t (free-threading) as a separate hazard if enabled—would require banning shared mutable core state without locks or running sim single-threaded only.

- **Gap:** Will Wilson FDB simulation talk not cited line-by-line; BUGGIFY probabilities taken from `Buggify.h` (Primary).

- **Gap:** Hexfare application source tree is not yet present beyond research docs; module paths are **planned** per study brief.

---

## Deterministic simulation testing and sans-IO (prose findings for parent report)

According to the seedkv/dkv simulator package comment in `sim/sim.go` (SeedKV `sim/sim.go`), a correct discrete-event run depends on every message’s `String()` being deterministic, every random draw coming from seeded streams, and tie-breaking on events using insertion order. This suggests Hexfare should require deterministic `repr` for wire events and effects in traces, and should never use `id()` or object address in trace lines.

FoundationDB’s model activates a buggify section once per `(file, line)` with probability 0.25, then fires with 0.25 on later entries ([`Buggify.h`](https://github.com/apple/foundationdb/blob/58f80b14ae6dc8a431585ecf76671892c67a35c9/flow/include/flow/Buggify.h) (accessed 2026-11-28, confidence: High, tier: Primary)). The Go port uses named sites instead of line numbers, which fits Python better for `sim/buggify.py` call sites in `core/matching.py`.

TigerBeetle’s liveness transition restarts down core replicas, heals the network, and disables fault probabilities ([`vopr.zig`](https://github.com/tigerbeetle/tigerbeetle/blob/0aeb306561365e21b97775c729bfc439f6c16d72/src/vopr.zig) (accessed 2026-11-28, confidence: High, tier: Primary)). Hexfare’s ride-domain analogue is: after `MaxTime`, stop killing shards and dropping messages, then require every open rider request to reach terminal state within `LiveWithin`.

The sans-IO documentation states that protocol libraries should operate on bytes or text alone so synchronous and asynchronous hosts can share logic ([sans-io.readthedocs.io](https://sans-io.readthedocs.io/) (accessed 2026-11-28, confidence: High, tier: Established)). Combined with websockets’ split `Protocol` ([`protocol.py`](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/protocol.py) (accessed 2026-11-28, confidence: High, tier: Primary)), the pattern indicates Hexfare’s WebSocket framing stays outside `core/`, while JSON domain events enter the core as typed records.

Among Python DST packages indexed in 2024–2026, simloom 0.5.0 describes seeded scheduling, virtual time, simulated networks, and shrink-to-minimal schedule ([PyPI](https://pypi.org/project/simloom/0.5.0/) (accessed 2026-11-28, confidence: Medium, tier: Primary)) but targets unmodified asyncio programs rather than an external discrete-event world. This implies Hexfare should not delegate its matching sim to simloom unless the core is rewritten as asyncio—which would violate the stated sans-IO goal.

Hypothesis’s `RuleBasedStateMachine` runs random applicable rules and checks `@invariant` methods after steps ([`stateful.py`](https://github.com/HypothesisWorks/hypothesis/blob/7a8efed943070639af38697e0030c16791fd354d/hypothesis/src/hypothesis/stateful.py) (accessed 2026-11-28, confidence: High, tier: Primary)). This suggests an optional hybrid: rules generate rider/driver actions, invariants call into `sim/invariants.py`, and Hypothesis shrink reduces action sequences while ddmin reduces fault tokens—orthogonal minimization targets.

For planted bugs, seedkv registers corpus metadata and hunts with unmutated controls (`docs/BUGS.md` (SeedKV `docs/BUGS.md`) (accessed 2026-11-28, confidence: High, tier: Primary)). Hexfare should publish `results/bugs.json` with found/missed, seeds to reproduce, minimized token count, checker id, and require control sweep without mutant to avoid DIRTY STORM false finds.

Determinism self-test: run identical `Replay(schedule)` twice and compare `trace_hash`; optionally assert no hash collisions across seeds 1..N (`simtest.AssertDeterministic` (SeedKV `sim/simtest/simtest.go`) (accessed 2026-11-28, confidence: High, tier: Primary)). Wire as `pytest tests/test_determinism.py` with `PYTHONHASHSEED=0`.

---

*End of axis document.*