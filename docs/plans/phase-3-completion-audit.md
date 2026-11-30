# Phase 3 completion audit

30 November 2026. The requested implementation is a single-machine multi-process
research cluster with durable SQLite coordination and inherited OS pipes. It does
not replicate the database or recover from losing the machine. This audit supplies
the requirement-to-evidence mapping for phase-3-distributed.md.

## Requirements and evidence

- Stable driver-ID owners: HRW map and pinned logical membership; ownership and
  rejected-unmigrated-membership tests. Moving a process preserves logical ownership.
- Durable coordinator: immutable request payload, original deadline, current executor,
  visited shards and actor-bound cancellation persist in the ledger. Global retry first
  proves the former executor is terminal with no hold/assignment. An uncertain timeout
  never permits reassignment. Candidate ordering is global at query time; reservations
  revalidate local eligibility, without claiming an atomic snapshot across all shards.
- Peer transport: inherited pipes restrict access to spawned local workers. JSON frames
  are capped at 64 KiB, RPC concurrency at 64, and command RPCs at five seconds including
  send. A timeout terminates the worker; supervision replays before further service.
- Durability: FULL synchronous WAL writes ingress, digest and critical effects atomically.
  Replay checks configuration and every state digest. Failed appends poison the actor.
- Effects: stable shard/sequence/ordinal identities, recipient-checked acknowledgements,
  replay on reconnect/retry in batches of 32, stale-offer rejection and client deduplication.
  Reference clients reconcile the assignment returned by re-registration. Delivery is
  at least once; application actions must remain idempotent across client restarts.
- Handoff: atomic placement/epoch update; stale writes fail; queued old-epoch frames
  are rejected. The supervisor drains old drivers/processes and starts the target node
  behind the same gateway endpoint. Reference drivers explicitly reconnect after 1012.
- Gateway fencing: canonical-ledger-path nonblocking OS file lock, released at process
  exit. This is local exclusion, not a distributed lease across machines/filesystems.
- Recovery: real worker kill and restart, explicit two-process committed-assignment
  handoff, kill after accept with client delivery suppressed, original effect redelivery,
  original assignment recovery, and preserved terminal request retry after gateway restart.
- Timing/failure: downtime expires holds/deadlines; SIGSTOP models a peer pause and
  proves bounded timeout/termination. A first forward after the coordinator deadline
  cannot publish an offer. Clock discontinuity and old schemas fail closed.
- Invariants: focused tests and a deterministic 100-seed two-shard domain campaign
  exercise duplicate ingress/accept/completion, dropped deliveries, late acceptance,
  restart, handoff and stale owners. No duplicate active driver/request assignments
  or hold/assignment overlap is allowed. Every tape and final digest is re-executed.
  The campaign is virtual domain scheduling; real OS faults are tested separately.
- Portable evidence: faults.json, profile.json, tests.xml and manifest.json under
  results/phase3. scripts/verify_phase3.py checks file hashes then re-executes every seed.
  The campaign test rejects both altered checksums and semantically changed tapes.
- Profiling: 40 drivers and 30 sequential committed rides per one-/two-shard arm.
  Gateway cProfile includes startup/shutdown and event-loop/IPC waiting; worker CPU is not profiled. The
  raw results and samples are preserved. This is a timing diagnostic, not capacity
  evidence. Phase 2 throughput measurements do not transfer to this durable path.

## Verification commands

```sh
.venv/bin/hexfare cluster-campaign --seeds 100 --out artifacts/faults.json
.venv/bin/hexfare cluster-replay artifacts/faults.json
.venv/bin/python scripts/profile_cluster.py --out artifacts/profile.json
.venv/bin/python scripts/verify_phase3.py results/phase3
.venv/bin/python -m pytest -q --junitxml=results/phase3/tests.xml
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
```

The final JUnit receipt, evidence manifest and commit history record the completed
release gates. This audit retains the original single-host research scope. Batch/road
bindings in durable mode, replicated storage, membership expansion, public authentication,
a distributed live map, automatic driver reconnect and sustained capacity are future work.
Logs/outbox history are retained for bounded experiments; full-state hashing, synchronous
SQLite writes and serialized coordination impose costs requiring further measurement.
