# Implementation status

The 29 November implementation starts with a usable single-authority alpha. The original build
plan is a research input; its HRW geographic handoff and TTL-only restart recovery are superseded.

## Available

- Packaged Python CLI, locked dependencies and optional serve/matching extras.
- Driver sessions, monotonic location sequences, holds, acceptance, commitment and cancellation.
- H3 candidate buckets and exact-radius filtering, greedy and bounded dense batch policies.
- Deterministic synthetic simulation, state/effect digests, ingress replay and bounded seed sweeps.
- Two directed mutation demonstrations with expected checkers and clean controls.
- Asyncio WebSocket server, bounded writer queues, a live synthetic city and offline replay viewer.
- A single-process open-loop smoke generator retaining every intended rider operation.
- A paired synthetic greedy/batch comparison and an isolated surge controller primitive.

## Next increments

1. Replay failure bundles and automatic schedule minimization; expand the corpus from real faults.
2. Historical TLC manifest/fetch adapter and more realistic driver travel and progress models.
3. Integrate and evaluate surge with explicit behavioural assumptions and held-out scenarios.
4. Prometheus/HDR export, calibrated multi-process loading and repeated 10K-socket measurements.
5. Richer H3 map layers, scenario comparisons and incremental feed snapshots.
6. Static driver-ID owners and request coordination; then durable recovery in a separate release.

Testing is intentionally focused for this implementation pass. Reference state machines, property
testing, exhaustive schedules and a large compatibility matrix remain planned. See DESIGN.md for
current guarantees. No performance headline or production-readiness claim is made.
