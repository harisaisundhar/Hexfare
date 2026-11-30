# Phase 3: distributed authority and recovery

Status: **complete for the local research cluster** (30 November 2026). The final requirement/evidence mapping
is in [Phase 3 completion audit](phase-3-completion-audit.md); the checklist below
records the completed gates and their scope. This phase replaces the release-only Phase 3
in the original historical proposal. The requested outcome is a local multi-process
cluster whose driver obligations survive process restarts and shard handoff. Release
polish and promotion follow the verified distributed implementation.

## Safety contract

1. A driver's stable ID determines its home shard. Moving across H3 cells changes
   discovery geography, not ownership of an active hold or assignment. Shard-map
   versions and membership changes require a fenced migration protocol.
2. An authority may mutate or publish effects only while it holds the current durable
   epoch. A takeover increments that epoch before replay. Messages to clients and
   peers carry epoch and operation identity so late old-owner messages can be rejected.
3. A ride request has one durable coordinator selected by request ID. Retry with the
   same ID and payload returns the same outcome. Peer offers and reserve decisions
   are idempotent and address a single driver owner. A coordinator crash cannot make
   an accepted assignment disappear or create a second assignment.
4. Every successful command is durable before an offer, assignment or result is
   delivered. A failed append stops that process. Recovery replays a contiguous
   ingress prefix and recreates outstanding deadlines. Commit evidence and pending
   outbox deliveries survive interruption.
5. Missing peers produce explicit unavailable results or bounded waiting. They do
   not silently shrink a search radius or misrepresent a global no-supply result.

## Completion gates

- [x] Stable driver-ID owners, pinned logical membership and versioned process placement.
- [x] Durable ingress, configuration/digest verification, epochs and recovered deadlines.
- [x] Bounded inherited peer pipes and operation identities; sole-executor coordination.
- [x] Global retry after terminal retirement proof; durable deadline and cancellation.
- [x] Atomic critical outbox, recipient-checked acknowledgement and reconnect delivery.
- [x] Two real worker processes, cross-shard rides, duplicate request/accept handling.
- [x] Failed-worker supervision, gateway exclusion and live process handoff orchestration.
- [x] Kill after durable accept before client delivery; identical assignment/effect replay.
- [x] Downtime, peer pause, stale owner, client epoch, clock discontinuity and deadline tests.
- [x] Deterministic 100-seed domain fault campaign and strict portable replay.
- [x] Sequential socket profiling with raw samples and explicit non-capacity scope.
- [x] Complete regression, lint/format, package build and evidence-integrity gates.
- [x] Updated design/protocol/readme, completion audit and personal commits on main.

The detailed requirement-to-test mapping, reproduction commands and interpretation
limits are in [Phase 3 completion audit](phase-3-completion-audit.md).
Evidence is under results/phase3, including the full JUnit receipt and SHA-256 manifest.

## Current boundary

`hexfare cluster-serve --ledger-path PATH --shards s0 s1` runs the local cluster.
The durable standalone server remains available via `serve --ledger-path PATH --shard-id ID`.
Use `handoff-shard` with the current expected epoch to move a logical shard's process node.
The supervisor keeps the gateway endpoint stable and closes driver connections for explicit
re-registration; riders retry their original request IDs after uncertain responses.

The laboratory uses one machine, shared SQLite WAL, inherited pipes and a POSIX gateway
lock. It has no replicated database, machine-loss failover or public authentication.
Membership expansion, durable batch/road models, a distributed live map and sustained
capacity measurement are future work. Logs and outbox history are retained for bounded
experiments. Driver positions and assignments survive process restart, while recovered
sessions remain offline until re-registration. Same-boot monotonic time is required;
a clock reset fails closed for reconciliation. Clients must deduplicate at-least-once
effects and use idempotent assignment actions. See the audit for test scope and evidence.
