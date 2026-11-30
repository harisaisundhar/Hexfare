# Implementation status

The 30 November Phase 3 increment adds stable identity shard mapping, a SQLite
ingress ledger with explicit epoch takeover, and replay of committed single-authority
state and pending timers. It is the first recovery slice. Cross-shard request
coordination and state migration remain open in the
[Phase 3 distributed plan](plans/phase-3-distributed.md).
The next increment adds operator-controlled versioned placement, two-process handoff
proof, pinned request coordinator records and outbound authority metadata. The reference
client can reject stale frames across reconnects when given a shared authority fence.
The latest Phase 3 increment adds terminal-proof global retry across shards, persisted
request deadlines and cancellation, delivery/actor acknowledgements for durable critical
effects, and placement-aware worker restart. A real process kill after a durable accept
with suppressed client delivery preserves the original assignment and effect identity.
The full regression gate passed 57 tests before the final added crash-boundary case;
the subsequent focused cluster/recovery gate passed 19 tests. Ruff and format checks
pass. The distributed fault campaign and profiling gates remain open in the Phase 3 plan.

The 29 November implementation provides the complete local single-authority lab workflow. The original build
plan is a research input; its HRW geographic handoff and TTL-only restart recovery are superseded.

## Available

- Packaged Python CLI, locked dependencies and optional serve/matching extras.
- Driver sessions, monotonic location sequences, holds, acceptance, commitment and cancellation.
- H3 candidate buckets and exact-radius filtering, greedy and bounded dense batch policies.
- Deterministic synthetic simulation, state/effect digests, ingress replay and bounded seed sweeps.
- Two directed mutation demonstrations with expected checkers and clean controls.
- Failure capture for step/check/solver/finalization errors, checksummed immutable bundles, and
  exact failure replay. Traces spool after 1 MiB with a 64 MiB byte cap and 1 MiB record cap.
  Complete budget stops replay; oversized records/storage errors retain explicitly incomplete
  evidence. Checksumming, saving and failure replay stream JSONL.
- Bounded subprocess reduction of directed, synthetic and historical driver/request roots,
  for greedy and batch policies. Original IDs, keyed draws, ping phases and the horizon stay fixed;
  consequences regenerate through the same simulator. Original/reduced repeat verification,
  mutant controls and final bundle replay gate minimality. Timeout and cancellation preserve the
  best completed candidate. Worker traces remain on disk; legacy success traces remain readable.
- Asyncio WebSocket server, bounded writer queues, a live synthetic city and offline replay viewer.
- Single-process smoke and supervised eight-process open-loop generators retaining every intended
  rider operation, synchronized start barriers, warm fleet heartbeats, explicit schedule validity
  and ping acknowledgement latency. Measured overload is retained separately from valid capacity.
- Official coordinate-era TLC fetch/import, source receipts/checksums, timezone and quality
  validation, stable normalized trip roots and filtering/selection accounting.
- Pickup/occupied movement with observed historical durations, final dropoff location before
  release, and busy-driver heartbeats through drain. Idle supply waits at its last destination.
- Streaming successful run bundles and execution-scoped compatibility alongside legacy replay.
- Supervised paired greedy/batch and fixed-price/surge sensitivity studies, matched workload/fleet
  hashes, complete demand denominators, conditional wait/busy metrics, partial receipts and JSON/CSV.
- A study inspector with run selection, replay seeking, driver trip phase, dynamic bounds, H3
  cells, source sampling disclosure and global counts distinct from rendered samples.
- Live Prometheus counters/gauges and cumulative ingress-wait/transition histograms.
- Frozen OSM-derived directed road graphs, segment snaps, one-way/turn-aware shortest-time costs
  for greedy and batch matching, weighted road-path movement and explicit access connectors.
- Graph/profile-bound replay and reduction, conservative restriction/coverage accounting, and
  training/held-out slowdown calibration with conditional error/coverage receipts. No live traffic.

The diagnostic checkpoint passed 18 focused tests and the local lab checkpoint passed 24. Routing
adds six focused cases for direction/snapping/turns, matching costs, movement/replay/reduction,
search-budget capture and held-out target isolation. The research workflow adds
normalization/DST/quality, historical movement/reduction, successful bundle integrity, paired study
accounting, timeout receipts, scoped compatibility and telemetry acceptance cases. Official-data
smoke retained 196 of 200 fetched rows and completed all eight paired arms with strict replay.
The ordered source prefix is disclosed; these are functional acceptance results, not population
research or capacity measurements. Release verification is recorded in the
[lab plan](plans/single-authority-research-lab.md).

## Next increments

1. Extend the [diagnostic design](plans/failure-artifacts-and-minimization.md) with richer fault
   roots and durable interrupted-run journals. Current reduction is one-minimal under deleting
   complete root groups with a
   fixed model and horizon; it makes no event-level or global-minimality claim. Infrastructure/solver
   exceptions and resource-budget observations are capture/replay-only reduction targets. Actor state and viewer frames have separate
   memory costs; trace limits do not imply a bound on total process memory.
2. Modern zone-only/Parquet adapters with declared spatial uncertainty, richer road/conditional
   restriction support, time-varying traffic, calibrated driver behaviour and supply initialization.
3. Powered multi-window held-out experiments and calibrated price response. The implemented surge
   model is an explicit sensitivity experiment, not a finding about real rider economics.
4. Longer isolated capacity measurements and statistical tail validation. Phase 2 now includes
   eight-process 10K-driver valid SLO brackets, fixed endpoint replications, raw receipts and a
   recomputable pooled analysis. Short-window results vary and the longer control was generator
   invalid; see [measurement closeout](plans/phase-2-measurements.md).
5. Incremental observer snapshots and larger map rendering budgets after measurement.
6. Static driver-ID owners and request coordination; then durable recovery in a separate release.

Testing is intentionally focused for this implementation pass. Reference state machines, property
testing, exhaustive schedules and a large compatibility matrix remain planned. See DESIGN.md for
current guarantees. No performance headline or production-readiness claim is made.
