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
