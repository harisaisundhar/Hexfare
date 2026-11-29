# Phase 2 capacity evidence

`pooled.json` recomputes all valid fixed-source endpoint cohorts. Its exploratory service-target
bracket is **5–25 requests/s**, with 10,000 persistent driver sockets at 1 Hz, eight workers,
30-second arrival windows, ten-second warmup, uvloop and explicit warmup freezing. The synthetic
hotspot workload has eight-second trips and excludes pickup occupancy. This is not a city-wide
road-model capacity claim.

At 5/s the pooled p99 is 25.97 ms over 300 intended requests. At 25/s it is 116.97 ms over 750
requests. Both cohorts commit every request and acknowledge every intended GPS tick. One of the
individual 5/s runs nevertheless misses the tail target. The invalid 25/s arm is retained and
excluded from pooling. Separate windows are not one sustained run; the 60-second control is
generator-invalid. No production SLA, CPU saturation ceiling or 500 matches/s result follows.

The `replication-*` directories contain the fixed design, including every miss and invalid arm.
The exploratory sweep separately observes a valid 10–25/s crossing. The default-GC and Python
3.13 controls are diagnostic attempts with different protocols; they are not comparative runtime
findings. `controls.json` retains the complete local diagnostic-report ledger.

Worker receipts are losslessly compressed JSON. Each export has its own SHA-256 manifest, and
the root manifest covers the complete evidence directory. Implementation snapshot `465c0ae`
contains the measured hot-path changes. The fixed-source measurement hash is recorded in every
receipt; later report formatting and backpressure-guard hardening are tracked separately in Git.

To recompute the fixed endpoint analysis without running sockets, first expand the archived
worker JSON files, then run:

```sh
python scripts/analyze_capacity.py \
  results/phase2/capacity/replication-0-low \
  results/phase2/capacity/replication-0-high \
  results/phase2/capacity/replication-1-low \
  results/phase2/capacity/replication-1-high --out /tmp/capacity-pooled.json
```

The script verifies raw per-arm metrics, rejects mixed configurations/sources, retains excluded
arms and recomputes quantiles rather than averaging them. The recomputed paths differ when
analyzing exported directories; the pooled points and bracket remain identical.

`matching`, `surge` and `index` JSON/PNG pairs were regenerated on the final execution contract.
All five experiment traces replay exactly. `selection-micro.json` is a verified component
comparison, and `profile.json` is a setup-only diagnostic that never qualifies as a capacity run.
