# Implementation status

The 29 November implementation starts with a usable single-authority alpha. The original build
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
- Bounded subprocess reduction of directed groups and general synthetic driver/request roots,
  for greedy and batch policies. Original IDs, keyed draws, ping phases and the horizon stay fixed;
  consequences regenerate through the same simulator. Original/reduced repeat verification,
  mutant controls and final bundle replay gate minimality. Timeout and cancellation preserve the
  best completed candidate. Worker traces remain on disk; legacy success traces remain readable.
- Asyncio WebSocket server, bounded writer queues, a live synthetic city and offline replay viewer.
- A single-process open-loop smoke generator retaining every intended rider operation.
- A paired synthetic greedy/batch comparison and an isolated surge controller primitive.

The diagnostic checkpoint passes 18 focused tests and a 20-seed correctness/replay sweep with
zero violations. The documented synthetic expiry example reduces 18 root groups/37 events to
2 groups/5 events, preserving its failure and passing the healthy control. A clean base-wheel
installation runs successful simulation/replay and replays the reduced failure without serving
or matching extras. These are functional acceptance results, not statistical research or capacity
measurements.

## Next increments

1. Extend the [diagnostic design](plans/failure-artifacts-and-minimization.md) with execution-scoped
   compatibility hashes, richer fault roots, durable interrupted-run journals and streaming success
   export. Current reduction is one-minimal with respect to deleting complete root groups under a
   fixed model and horizon; it makes no event-level or global-minimality claim. Infrastructure/solver
   exceptions and resource-budget observations are capture/replay-only reduction targets. Whole-package
   source compatibility remains conservative. Actor state and optional viewer frames have separate
   memory costs; trace limits do not imply a bound on total process memory.
2. Historical TLC manifest/fetch adapter and more realistic driver travel and progress models.
3. Integrate and evaluate surge with explicit behavioural assumptions and held-out scenarios.
4. Prometheus/HDR export, calibrated multi-process loading and repeated 10K-socket measurements.
5. Richer H3 map layers, scenario comparisons and incremental feed snapshots.
6. Static driver-ID owners and request coordination; then durable recovery in a separate release.

Testing is intentionally focused for this implementation pass. Reference state machines, property
testing, exhaustive schedules and a large compatibility matrix remain planned. See DESIGN.md for
current guarantees. No performance headline or production-readiness claim is made.
