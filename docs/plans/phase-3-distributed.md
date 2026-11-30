# Phase 3: distributed authority and recovery

Status: **in progress** (30 November 2026). This phase replaces the release-only Phase 3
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

## Implementation order and completion gates

- [x] Stable identity HRW owner map with deterministic member ordering and movement
  independence. This is a primitive; membership change does not yet migrate state.
- [x] Single-machine SQLite WAL ingress, synchronous durability, explicit epoch
  takeover and old-epoch fencing. A pinned configuration and per-transition state
  digest make divergent replay fail closed. Replay restores commitments and timers.
  Current durable serving remains a single authority; this is a recovery slice.
- [ ] Add a versioned placement manifest and operator-controlled migration: quiesce
  old owner, transfer complete state plus last log sequence, atomically publish new
  epoch/owner, reconnect clients, and reject delayed old-owner commands.
- [ ] Add peer transport and request coordinator: bounded frames/queues, authentication
  on loopback, retries, operation IDs, reserve/accept/release, duplicate delivery and
  timeout handling, stable request routing and global candidate ordering.
- [ ] Run at least two real shard processes with direct driver ownership and cross-shard
  rides. Prove one active assignment per driver through duplicate requests, delayed
  acknowledgements, peer loss and reassignment.
- [ ] Kill an authority after a durable accept and before delivery; recover it with
  the same assignment. Inject a stale owner and verify it cannot publish a new commit.
  Verify hold/deadline progress after downtime, including ambiguous client timeouts.
- [ ] Add deterministic multi-shard fault simulation, portable replay artifacts, and
  a focused integration matrix for partition, restart, handoff and clock discontinuity.
- [ ] Profile the cluster path, document capacity impact and release scope; update
  README, design, protocol and progress with actual measured outcomes. Run focused
  tests, lint and replay gates; commit on `main` with personal author identity.

## Current boundary

`hexfare serve --ledger-path PATH --shard-id ID` exercises durable single-authority
recovery. The ledger is local SQLite, so it is not a replicated fault-tolerant store.
The monotonic clock is expected to continue across process restarts on the same boot;
if it resets, the shard refuses automatic recovery. A new server run ID requires clients
to reconnect and retry their original request IDs. The current wire protocol does not
yet carry a shard-map version or reject stale delivered messages on the client. These
are Phase 3 work items, not completed claims.

The durable path currently computes a full state digest per command and uses synchronous
SQLite writes in the event loop. It establishes a safety baseline, with throughput and
latency still to be measured and improved before distributed capacity claims.
