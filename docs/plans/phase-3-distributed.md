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
- [ ] Finish placement and handoff. The local ledger now atomically advances a
  versioned placement and epoch, and the target replays the shared committed log.
  Durable outbound frames carry shard, placement, epoch and run ID; the reference
  client can retain a fence across reconnects. The cluster supervisor observes
  placement changes, drains the old process and driver connections, and starts the
  target node using the same stable gateway endpoint. The focused test exercises
  this live orchestration and the separate two-process handoff preserves a committed
  assignment. Full fault campaign and portable evidence remain open.
- [ ] Add peer transport and request coordinator: bounded frames/queues, authentication
  on loopback, retries, operation IDs, reserve/accept/release, duplicate delivery and
  timeout handling, stable request routing and global candidate ordering. The ledger
  now pins a request ID and payload to its first coordinator across map versions;
  peer execution and candidate fanout remain open.
- [ ] Harden the experimental `cluster-serve` path. It starts one worker process per
  shard over bounded inherited local pipes, fans candidate queries out, pins an
  executor before dispatch and replays committed results on retry. It pins membership
  and marks recovered drivers offline. The coordinator currently runs in the gateway,
  which serializes client commands. Global retry now requires a durable terminal
  retirement proof from the previous executor before moving to an unvisited shard.
  A persisted deadline bounds the whole request; ambiguous worker timeouts do not
  authorize reassignment. Durable actor-bound cancellation blocks queued retries.
  Peer partition fault coverage remains required. A
  supervisor now restarts a failed local worker, fences its previous epoch and closes
  its driver connections for explicit re-registration. A nonblocking OS file lock
  excludes another gateway using the same ledger on the same host; process exit
  releases it. This is not a distributed lease across machines or filesystems.
  Critical outbound effects are stored in the same SQLite transaction as ingress,
  delivered with stable IDs, and acknowledged by the connected actor. Reconnection
  replays unacknowledged effects in bounded batches; obsolete offers are discarded.
  The reference client deduplicates effects and assignment timers and reconciles
  the active assignment returned by re-registration. Outbox history is retained for
  this bounded laboratory; compaction remains a future storage optimization.
- [x] Live decline retry from a driver on s0 to a driver on s1, followed by a real
  s1 process kill and redelivery of the original unacknowledged committed result
  with identical effect ID and assignment ID.
- [ ] Run at least two real shard processes with direct driver ownership and cross-shard
  rides. Prove one active assignment per driver through duplicate requests, delayed
  acknowledgements, peer loss and reassignment.
- [x] Prove explicit handoff between two real processes with the shared ledger:
  stale writes fail and the target replays the committed state. This does not yet
  establish cross-shard matching or automatic failover.
- [x] Kill an authority after a durable accept and before delivery; recover it with
  the same assignment. Inject a stale owner and verify it cannot publish a new commit.
- [x] A real worker kill with a pending hold preserves deadline progress through
  downtime; recovery produces `deadline_exceeded`. Suspending a worker with SIGSTOP
  causes a bounded IPC timeout and process termination, preserving the uncertain
  operation boundary for replay. Further randomized schedules belong to the fault campaign.
- [ ] Add deterministic multi-shard fault simulation, portable replay artifacts, and
  a focused integration matrix for partition, restart, handoff and clock discontinuity.
- [ ] Profile the cluster path, document capacity impact and release scope; update
  README, design, protocol and progress with actual measured outcomes. Run focused
  tests, lint and replay gates; commit on `main` with personal author identity.

## Current boundary

`hexfare serve --ledger-path PATH --shard-id ID` exercises durable single-authority
recovery. The ledger is local SQLite, so it is not a replicated fault-tolerant store.
Use `--node-id` to bind the serving process to its placement node. An operator can
invoke `hexfare handoff-shard --ledger-path PATH --shard-id ID --from-node A
--to-node B --expected-epoch N`; the target starts with `--node-id B` and the same
ledger. The old process is fenced on its next write and cannot publish an uncommitted
snapshot. Clients still need manual reconnection to the target endpoint.
The monotonic clock is expected to continue across process restarts on the same boot;
if it resets, the shard refuses automatic recovery. A new server run ID requires clients
to reconnect and retry their original request IDs. The current wire protocol does not
yet carry a shard-map version or reject stale delivered messages on the client. These
are Phase 3 work items, not completed claims.

The durable path currently computes a full state digest per command and uses synchronous
SQLite writes in the event loop. It establishes a safety baseline, with throughput and
latency still to be measured and improved before distributed capacity claims.
