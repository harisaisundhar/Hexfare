# Phase 3 evidence

The 100-seed virtual durable-domain campaign completed with zero invariant violations
and every recorded schedule and final state digest was re-executed. It exercises two
logical shards; real sockets, worker kills, handoff and peer suspension are covered
separately in tests.xml. Finite schedules are evidence, not exhaustive proof.

profile.json records one sequential run of 40 drivers and 30 requests per arm. Both
arms committed all 30 requests. One-shard median/p99: 4.923/7.047 ms; two-shard:
5.063/7.979 ms. Polling, client, IPC and storage costs are included. The gateway interpreter profile includes startup and shutdown; worker CPU is not profiled. These small, shared-machine runs establish diagnostic timing;
they cannot identify a sustained capacity knee or validate a production SLA.

Reproduce and verify:

```sh
.venv/bin/hexfare cluster-replay results/phase3/faults.json
.venv/bin/python scripts/verify_phase3.py results/phase3
.venv/bin/python scripts/profile_cluster.py --out artifacts/profile.json
.venv/bin/python -m pytest -q --junitxml=artifacts/phase3-tests.xml
```

The manifest checksums evidence and records source fingerprints. Exact replay requires
compatible Python, H3 and application semantics; incompatible changes fail verification.
See docs/plans/phase-3-completion-audit.md for the requirement-to-evidence mapping.
