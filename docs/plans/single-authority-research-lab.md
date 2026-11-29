# Single-authority research laboratory

Implementation scope, 29 November 2026. Builds on `b8e06db`. The user has authorized completing
the local research workflow, starting with historical data and movement. Existing untracked
research and the original build plan remain unchanged. Distributed ownership and durable trip
recovery are separate releases.

## Release workflow

1. Fetch a bounded official coordinate-era TLC window, or import a local coordinate CSV.
   Preserve source URLs, SHA-256, timezone/window, selection limits and rejection counts.
   Reject ambiguous/nonexistent local timestamps and zone-only data; never invent GPS precision.
2. Normalize immutable trip roots: stable source-row IDs, arrivals, pickup/drop-off coordinates,
   observed occupied durations and reported distances. Validate normalized content hashes on load.
3. Drive the existing dispatcher and scheduler. Move through pickup and occupied legs, keep
   location pings current, complete at the recorded destination, and drain outstanding work.
   Use a declared straight-line position proxy; this release does not claim road routing accuracy.
4. Persist streaming successful runs, replay every ingress/effect, inspect movement and replay
   historical failures through existing capture/reduction contracts.
5. Run paired greedy/batch and surge-off/on arms with identical exogenous demand and fleet draws.
   Price response is an explicit experimental elasticity assumption, not a calibrated causal model.
   Include all offered demand in outcome denominators; label conditional wait metrics.
6. Produce portable run bundles, machine-readable reports and a local experiment inspector.
   Record environment, model assumptions, paired differences and exploratory uncertainty limits.

## Acceptance and boundaries

Focused regressions cover normalization/timezone/filtering, actual movement and final release,
historical replay/reduction, matched experiment inputs and outcome accounting. Run a bounded
official-data smoke, the existing small correctness suite, package checks and a browser check.
Do not begin an open-ended seed hunt or introduce performance thresholds without measurements.

Functional release completion means the workflow above works from a clean install. Production
reliability, statistically powered research, a large fault corpus, formal verification, calibrated
multi-process socket capacity and durable assignment recovery are not inferred from this release.
Keep these distinct from implementation acceptance in every report.

## Progress

- Complete: official coordinate fetch/import, bounded source checksums/receipts, stable normalized
  roots, explicit quality/selection counters and DST-safe time handling.
- Complete: shared historical/synthetic runner with pickup/occupied motion, final dropoff release,
  price-sensitivity admission and stable recipe masks for historical failure reduction.
- Complete: successful schema-3 streaming bundles, execution-scoped hashes, supervised paired
  studies, all-demand metrics, partial receipts, JSON/CSV and study/run inspection with H3 layers.
- Complete: live Prometheus metrics and a local socket smoke (4/4 requests committed; 8/8 driver
  ticks attempted; no failures). Browser run selection, pause/step/seek, phase inspection and
  H3 toggling verified; no browser error logs observed.
- Complete: 24 focused tests, including actual study timeout, and lint/format/JavaScript checks.
- Complete: official 200-row prefix from 23 January 2015, 18:00–18:10 New York time; 196 valid
  trips retained. Two seeds × four arms completed with identical paired workload hashes and strict
  replay. The sample/seed budget establishes functional acceptance, not a policy finding.
- Complete: 20-seed correctness/replay sweep with zero violations; both directed mutants detected
  three times with clean controls. Wheel/sdist content checked, including research docs and the
  hand-authored fixture, excluding private/cache/real-trip artifacts.
- Complete: clean base-wheel installation from outside the checkout performs coordinate import,
  historical movement/replay and a two-arm paired study. Recorded batch replay succeeds without
  SciPy installed. The final study is available in the local inspector. Local checkpoint follows.
