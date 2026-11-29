# Road-network routing increment

29 November 2026. Baseline `3fe86ea`. Authorized implementation: local road-network routing and
realistic travel-time models, focused tests, maintained progress. Preserve the existing research.

1. Normalize a bounded OSM XML extract into a checksummed directed motor graph. Honor access,
   direction and supported node-via turn restrictions. Fail closed for unsupported restrictions;
   retain source attribution, exclusion counters and coverage boundaries.
2. Route deterministically using segment snapping, directed partial edges, explicit access
   connectors, road speeds, signals and turn delays. No network I/O in dispatch or replay.
   No implicit straight-line substitute for an unreachable or out-of-coverage route.
3. Bind graph/profile fingerprints to dispatch configuration, matching costs, recipes and portable
   artifacts. Use road paths for movement. Historical occupied duration remains the default;
   modeled occupied duration is an explicit alternative.
4. Fit a bounded global slowdown factor on an explicit training split of historical occupied
   trips, report held-out error and coverage, and keep pickup-time validation limitations visible.
5. Expose graph import/fetch, calibration and road options through existing CLI/studies. Inspect
   road paths and source attribution. Verify directed detours, turn restrictions, snapping,
   replay/reduction and calibration separation with a compact regression suite.

The profile is a frozen research model, not navigation guidance or live traffic. Cropped graphs
may disconnect routes. Access connectors have their own distance/speed bound. Resource exhaustion
is an explicit error, never a fabricated no-route answer. Full lane/conditional/via-way restriction
handling, regional-scale acceleration and time-varying traffic are separate extensions.

## Implementation and acceptance

- Implemented graph import/fetch, typed travel port, segment snapping, directed/turn-state costs,
  bounded caches/search, road movement and graph-bound portable replay/reduction.
- Implemented training/held-out slowdown calibration, immutable profile receipts, CLI/study options
  and street/route/coverage/attribution inspection. Road frames cap visible vehicles at 32 to bound
  sampled geometry separately from the complete fleet and trace.
- Thirty focused tests pass; six new cases exercise direction/partial snaps, turns/conditional
  conservatism, greedy/batch road costs, movement/replay/reduction, budget capture and held-out isolation.
- Downloaded actual Midtown OSM data; the bounded normalized crop contains 165 nodes/207 directed
  edges. A four-arm synthetic study on that graph completes with identical paired workloads and
  exact replay. This is functional evidence with substantial unavailable-route coverage, not a
  travel-time accuracy result.
- The eight-row hand-authored calibration walkthrough fits on five rows and evaluates three
  held out. It is constructed data and validates fitting mechanics only.
- The five-trip real local sample has insufficient usable road routes for calibration. The tool
  refuses to fit. A buffered building-heavy map response exceeded the 16 MiB cap; a subsequent
  bounded roads-only source returned HTTP 502. No retry loop or invented real-data profile followed.
- Browser street context, road movement, coverage and OSM attribution verified without console
  errors. Clean base-wheel road import/calibration/movement/replay and recorded batch replay without
  SciPy verified. Final package/checkpoint receipts are recorded with the implementation progress.

## Follow-up: real trips and expanded map

An expanded Midtown extract (0.007° per side, 11,076,628 source bytes; graph hash
`6f88e6b37786234f44bbe88196c1bac6c607fcc5492b1ec4218d76b15a779921`) contains 276 nodes and
373 directed edges. A geographically filtered 23 January 2015 training-date sample contains
60 valid trips. Calibration routed 21 (15 training and 6 internal holdout) and could not route 39;
the fitted global slowdown was 1.408. Internal held-out mean absolute error was 312.4 seconds,
versus 305.3 seconds before fitting. This small result does not demonstrate improvement.

An independently fetched 30 January window yielded 57 valid trips; 29 routed and 28 did not.
The conditional mean absolute error for those 29 occupied-trip durations was 135.2 seconds
(median 64.9, p95 473.3). These are selected short trips in a small geography, not pickup ETAs.
The current OSM snapshot differs in time from the 2015 trips. Neither sample is representative
of a city-wide operating day. Local receipts: `artifacts/midtown-real-calibration.json` and
`artifacts/midtown-independent-evaluation.json`; raw inputs and graph remain in ignored data/cache.

This addresses the earlier inability to fit a real-data profile, but coverage and error remain
insufficient to treat the travel model as validated. Next: improve graph connectivity and snap
coverage with an auditable buffered extract, analyze exclusions and outliers, then evaluate on
additional independent dates and compare against an explicit baseline before policy claims.

Phase 2 remains open: the planned calibrated multi-process load generator and valid 10K-driver
knee, three measured experiment outputs/charts, and revised decisions around the original
multi-shard scope are not yet complete. Do not mark the phase finished on these calibration results.

The new `evaluate-travel` command makes the independent-date comparison repeatable and checks the
training receipt identity and non-overlapping time windows. On the 30 January sample, the baseline
conditional mean absolute error was 132.13 seconds and the fitted profile's was 135.15 seconds,
both on the same 29 routable trips; the remaining 28 trips are reported as unavailable. The fitted
model did not improve mean error in this small sample. Receipt: `artifacts/midtown-evaluation-paired.json`.

The subsequent [Phase 2 measurement closeout](phase-2-measurements.md) supersedes the open-work
list above. Complete-way import improves the graph to 333 nodes/440 edges and independent-date
coverage to 30/57, while fitted mean error remains worse than baseline. Eight-process benchmark
and three exploratory experiment reports/plots are checked in under `results/phase2`; stronger
capacity and calibration claims remain unmet and explicitly disclosed.
