# Reproducible local research

Hexfare's functional research workflow is ingestion → normalized trip roots → dispatch/movement →
verified run bundle → paired study → inspection/export. The live socket service exercises the same
dispatcher. Offline movement experiments and the artificial socket load supply model are distinct.

## Historical inputs

`fetch-tlc` queries the official [2015 coordinate archive](https://data.cityofnewyork.us/resource/2yzn-sicd.csv).
It selects only pickup/dropoff times and coordinates plus trip distance. It requests an explicitly
ordered prefix, caps rows at 10,000 and downloaded bytes at 64 MiB, and uses a network timeout.
There is no background download. Raw data and download receipts belong in ignored `data/cache/`.
The [TLC catalog](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) and
[dictionary](https://www.nyc.gov/assets/tlc/downloads/pdf/data_dictionary_trip_records_yellow.pdf)
are the authoritative schema references; TLC disclaims the accuracy of vendor-reported records.

`import-tlc` also accepts local CSV using `pickup_datetime`/`dropoff_datetime` or their `tpep_`
aliases. It requires actual coordinate columns. Zone-only Parquet ingestion remains outside this
release. Reconstructed centroids must never be described as measured pickup GPS. The optional
[road-network model](ROUTING.md) imports frozen OSM XML independently of the demand source.

Naive timestamps are New York local time; ambiguous DST folds and nonexistent spring-forward
times are rejected. Explicit offsets disambiguate local CSV input. Fetch windows stay within the
2015 archive. Import windows may span at most 24 hours, with half-open arrival bounds. Trips retain
their observed occupied duration, including dropoffs beyond the arrival window.

Quality rules require NYC bounds, positive distance, 1 second–6 hour occupied duration, no more than
250 km reported distance and a 60 m/s ceiling for both reported-distance speed and endpoint chord
speed. These are declared cleaning rules, not proof that a record is correct. Import scans at most
one million rows/64 MiB and retains only the earliest requested number of valid arrivals in memory.
Counters distinguish bad timestamps, invalid trips, out-of-window records and rows omitted by limit.

Normalized datasets store a canonical content checksum, source SHA-256/byte count, download receipt
when available, UTC origin, local timezone, fixed horizon, quality rules and stable source-row IDs.
Dataset loading checks content identity. Real driver identities are neither ingested nor inferred.
The initial fleet uses seeded synthetic Manhattan positions; it is not an estimate of historical supply.

An ordered API prefix is often a burst from the start of the requested window. It is useful for
functional acceptance and must not be presented as representative demand or a complete-window study.
For substantive research, predeclare complete windows, selection rules and multiple held-out dates.
The adapter does not fit model parameters or silently turn simulation seeds into independent days.

## Movement and observation

An assignment creates a pickup leg from the driver's current location to the request and an
occupied leg to the recorded destination. Pickup duration uses the configured haversine/speed ETA;
occupied duration uses the historical observation. Synthetic studies use seeded destinations and
declared synthetic trip duration. Linear interpolation describes a position proxy, not a road path.

With a road model, both legs follow weighted directed road paths; historical occupied duration
still defaults to the observation. Model duration is an explicit alternative. Road eligibility,
source/license, connector limits and conditional calibration coverage accompany the run.

Driver heartbeats compute position at delivery time. A final location ping places the driver at
dropoff before completion makes it available again. Idle drivers remain at their destination.
Arrivals stop at the fixed horizon; busy drivers continue reporting until their trips drain.
The simulator does not learn future demand to reposition supply.

Viewer sampling is independently bounded to 120 frames, 500 visible drivers and recent/active
requests. Global counters remain distinct from the rendered sample. H3 outlines show occupied
eligible-driver index cells. The full ingress trace, not the sampled map, is the execution evidence.
Road mode lowers the visible-driver cap to 32 to bound sampled route geometry.

## Paired studies

`research` runs the selected matching policies with surge off/on. A pair shares dataset window,
seed, potential arrivals/destinations/durations and initial fleet. A canonical workload hash gates
these comparisons. Policy-dependent reservations, availability, movement, replies and solver
results regenerate through the same world runner; they are not forced to remain identical.

The pressure controller uses EWMA arrivals and fresh eligible supply, hysteresis and a rate-limited
multiplier. Once per simulated second it updates from the preceding observed arrivals. At arrival,
a semantic keyed willingness draw admits demand with probability `multiplier ** -0.5`. At fixed
price all potential requests enter. A duplicate retains its original admission decision.

This elasticity is an explicit uncalibrated experimental assumption. No response curve was fitted
to observed rider choices; TLC pickups are already selected completed trips. The tool makes no
revenue, welfare, fairness, causality or calibrated demand-forecast claim.

Reports retain potential demand, price-balked/unmatched outcomes, commitment/completion counts,
conditional pickup/wait mean/p50/p95/max and busy time clipped to the arrival horizon. Wait includes
request-to-commit delay plus pickup; it conditions on matched requests, which can differ by arm.
Raw counts accompany fractions so reduced admission cannot masquerade as better fulfillment.

Each model replicate contributes paired differences. With at least five pairs the report includes
an exploratory 1,000-resample percentile interval; with fewer it omits the interval. Seeds on one
historical window vary simulated supply/faults, not the historical demand population. Replicate
summaries and pooled commitment fractions are labeled separately. Small smoke runs are not a
statistically powered policy comparison.

## Evidence and interruption

A study writes `report.json`, `report.csv` and immutable `runs/<pair-and-arm>/` directories. Each
arm is a child process with a configurable wall deadline, up to 600 seconds. Studies are capped at
80 arms. Timeout/failure stops new work and retains a partial report; cancellation returns 130.
Captured dispatch failures retain their own failure bundle. They are never scored as successful arms.

Successful run schema 3 contains:

- `manifest.json`: schema/kind/completeness, file checksums, environment and trace digest.
- `summary.json`: scenario/config, dataset provenance, demand/pricing ledger and metrics.
- `trace.jsonl`: complete ordered attempted ingress/effects and periodic state hashes.
- `frames.jsonl`: separately sampled movement/price/H3 views.
- `final_state.json`: the final state, not a durable restart checkpoint.

Bundle writing streams trace rows, synchronizes files and publishes the manifest last through a
staged-directory rename. Each diagnostic file is capped at 64 MiB; trace records at 1 MiB. Limits
bound retained diagnostic data, not total process RSS or arbitrary transition allocations. Legacy
successful v1 JSON remains supported. Failed executions use the existing schema-2 failure bundle.

Replay re-executes every core ingress and compares effects, periodic states and final digest.
New provenance records both full source and execution-scoped hashes. Inspector, CLI and study
orchestration changes do not invalidate core replay; changes to generation, observers, movement,
core/index/solver modules do. Python/H3 must match. Batch reevaluation also pins SciPy/NumPy;
recorded-result replay does not need those extras unless replaying a solver exception itself.

Historical failure recipes embed the validated original dataset. Reduction changes only the root
mask, retaining source-row identities and the original horizon; descendants regenerate. A successful
reduction is one-minimal under deleting complete groups, not globally/event minimal. Source and
artifact compatibility checks remain mandatory before treating results as comparable.

## Scope after functional completion

The local single-authority workflow is an implemented research instrument. Scientific conclusions
still require suitable data, calibrated models and an adequately powered preregistered protocol.
Modern zone-data adapters, regional/time-varying road models, larger fault corpora, formal/reference-model checks,
multi-process/HDR capacity calibration and durable interrupted-run journals are extensions.
Distributed ownership, replication and recovery of live assignments are separate system releases.
