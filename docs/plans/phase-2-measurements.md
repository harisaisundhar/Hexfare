# Phase 2 implementation and measurement ledger

## Completed capacity closure

The subsequent instruction requires finishing the stronger capacity gate. The earlier functional
closeout below is historical evidence, not completion of this remaining gate. Acceptance now
requires a valid passing rate and a higher valid failing rate with the same 10K-driver protocol,
retained worker evidence, a plotted bracket, and an independent confirmation run. Invalid
generators and a first-rate failure cannot establish a bracket.

Investigation found three avoidable costs: full-radius enumeration for greedy selection, resolving
wire type annotations for every GPS frame, and creating a separate timeout task for every client
send. Greedy search now visits occupied cells by a conservative spherical lower bound and stops
only after rounded-cost ties are impossible; road-cost and batch paths retain full enumeration.
The wire schema is cached while strict field/type validation remains. Sends use an asynchronous
timeout scope when the write buffer can block; whole-frame sends safely below the high-water
mark avoid allocating a timeout timer for each GPS tick. The actor yields after 64 transitions
to let network writers drain while preserving FIFO mutation order. Oracle tests compare nearest
selection against the complete exact-distance query,
including eligibility, movement, removal, zero radius and coarse rounding ties.

Tail measurements also expose GC and redundant transport heartbeat overhead. Dedicated benchmark
processes can explicitly freeze their long-lived warmup state, as the original build plan proposed.
This requires a fresh owned authority per rate. Server and worker receipts declare the GC policy,
frozen object count and freeze acknowledgement. Collection remains enabled for newly allocated
objects; freezing is undone during cleanup or reclaimed when the bounded process exits. Normal
serving does not freeze client state. Benchmark transport pings are disabled on both ends because
the measured application GPS/Pong cadence already provides liveness. Normal serving retains its
transport heartbeat policy. The runtime choice is explicit: asyncio or optional uvloop.

Measurement controls now include a 500-connections/s fleet ramp, globally interleaved driver
positions/ping phases and rider arrivals, ten seconds of warmup, and a common fixed six-second
observation drain. No worker closes its fleet while another is still inside that observation
window. Driver lag/RTT histograms merge count-weighted samples at one-microsecond ceiling
resolution; percentiles are not averaged across workers. Server run IDs, epochs and execution
fingerprints are checked. Results retain all intended requests, p99.9, and cumulative host
ingress/GPS/offer-write/GC telemetry with peak RSS where supported. Bounded rider scheduling spin
is optional and declared in receipts. A bracket is never inferred from generator failure.

The measured gate is an **empirical service-target capacity bracket**: valid generators, at least
99% committed, at least 99% of all intended requests terminal within 50 ms, terminal p99 at most
50 ms, and acknowledgement of all intended GPS ticks. This is distinct from a CPU saturation
ceiling or a statistically validated production SLA.

The exploratory 30-second sweep passed 5/s (p99 5.92 ms) and 10/s (31.29 ms), then failed 25/s
(58.89 ms), with valid generators throughout. The subsequently fixed-source endpoint design ran
two independent 30-second replications at each of 5/s and 25/s. Both 5/s generators were valid:
one arm missed at 57.02 ms and the other passed at 5.49 ms. At 25/s, one generator was invalid
and the valid arm failed at 116.97 ms. Every arm, including the miss and invalid generator, is
retained in `results/phase2/capacity`.

Recomputation from all valid fixed-source endpoint receipts gives the pooled **5–25 requests/s**
bracket. At 5/s, 300/300 requests commit, 298/300 finish within 50 ms and pooled p99 is 25.97 ms.
At 25/s, 750/750 commit, the on-time fraction is 98.13% and p99 is 116.97 ms. All 900,000 GPS
ticks in these valid cohorts are acknowledged. Quantiles are recomputed from observations, not
averaged. Pooling does not conceal the individual 5/s miss: its presence and the excluded invalid
25/s arm are explicit fields in `pooled.json`. The second replication independently contains
a valid passing 5/s arm and a valid failing 25/s arm.

The 60-second control was generator-invalid and provides no sustained-capacity conclusion. The
host is a shared 10-core MacBookPro18,3 with 16 GiB RAM; a post-control snapshot showed substantial
memory compression. That is resource context, not proof that every outlier came from one cause.
The current evidence supports short-window SLO crossings with per-run variability. Neither
500 matches/s, a long-duration SLA, nor a universal capacity number is claimed.

The dense-selection diagnostic verifies the same answers over 100 query points in alternating
repetitions. Mean selection time is 9.79 ms for full-radius selection and 0.40 ms for bounded
nearest selection. This is a component diagnostic, not a socket-throughput result. The original
server profile also records repeated type-hint resolution; its setup-only profiled attempt is
explicitly excluded from capacity results.

Phase 2 is complete for the selected single-authority laboratory: road/data evaluation, bounded
multi-process measurements with valid two-sided brackets, all three experiment reports/charts,
five strictly replayed experiment runs, road replay, and the live registration/GPS/commit/observer
test. Thirty-nine tests pass; the live-feed/backpressure additions also pass the focused nine-test suite.
Lint, formatting, JavaScript syntax and package builds pass. Source implementation checkpoint:
`465c0ae`. The distributed-shard proposal remains future scope.

Reproduce a new measurement with the README command, export it with `hexfare bench-report`, and
recompute endpoint pooling using `scripts/analyze_capacity.py` on its raw measurement directories.
That script rejects differing configurations/sources and verifies per-arm metrics against the
raw worker evidence before pooling. Archived worker receipts are losslessly compressed JSON and
have checksummed manifests. The reference inputs and prior road-calibration receipts remain in
`results/phase2`; current experiment reports and measurement evidence are in its `capacity` folder.

## Earlier checkpoint evidence

29 November 2026. Continues the single-authority architecture in the lab and routing plans.
Distributed sharding, peer handoff and durable recovery remain a separate release; the original
two-shard exit criterion does not describe this implementation.

Implemented in this increment:

- Explicit complete-way import option retains supplied road geometry beyond a requested crop.
  It preserves restrictions and barriers; the resulting envelope is not a coverage guarantee.
  Existing clipped imports retain their previous behavior.
- Independent-date travel evaluation checks training identity and disjoint windows, compares
  baseline and fitted errors on identical routed cohorts, and counts unavailable endpoints.
- Eight spawned load processes share an atomically published monotonic epoch. Intended rider
  requests are interleaved globally; setup has a bounded readiness barrier and warm heartbeats.
  Worker failure terminates siblings and retains receipts/logs. Each worker uses unique request
  identities. All intended operations remain in outcome denominators. Ping acknowledgements
  expose actual send-to-ack latency separately from intended-time rider latency.
- Generator validity follows the original schedule-lag rule: rider p99 at most the lesser of
  50 ms and 10% of the global rider period; driver p99 at most 50 ms. Changing this rule requires
  a new receipt. Invalid runs do not establish a knee or a capacity headline.
- Matching, synthetic MSG-location spike and exact-recall spatial-index workflows produce JSON
  and PNG outputs. The spike translates observed displacement templates to a synthetic event
  location and changes arrival times; it is explicitly not an observed stadium event.
- Spatial comparison uses the production H3 index, a six-character geohash bit-grid bucket
  implementation and libspatialindex R-tree, with identical points and spherical brute-force
  recall/precision checks at 1, 2 and 3 km. This is a local NYC experiment, not a global cover claim.

Commands (new output directories required):

```sh
uv sync --extra serve --extra matching --extra research
hexfare import-roads data/cache/midtown-expanded.osm --retain-complete-ways --out data/cache/midtown-complete-ways.json
hexfare evaluate-travel --road-graph data/cache/midtown-complete-ways.json --training data/cache/midtown-day-train.json --evaluation data/cache/midtown-day-test.json --profile artifacts/phase2-calibration.json --out artifacts/phase2-evaluation.json
hexfare serve
hexfare bench-multi --drivers 10000 --seconds 10 --out artifacts/benchmark
hexfare phase2-experiments --dataset data/cache/tlc-20150123-1800-final.json --out artifacts/experiments
```

Road evidence: retaining complete supplied ways grows the graph from 276/373 nodes/edges to
333/440. Training coverage improves from 21/60 to 22/60; independent-date coverage from 29/57
to 30/57. Baseline mean absolute error is 133.05 seconds, fitted error 138.62 seconds. The
slowdown fit worsens mean error; this is a measured miss, not validated ETA calibration.
Primary Overpass POST returned 502, alternate endpoint timed out, primary GET returned 406.
No relaxed access permissions or fabricated geometry followed those source failures.

Measurement closeout: all three experiment JSON/PNG pairs and the load plot are retained in
`results/phase2`, alongside raw worker receipts, normalized inputs, graph and calibration receipts.
The eight-process 10K-driver run has valid aggregate rider p99 scheduling lag of 2.472 ms against
the declared 4 ms budget. At the first tested 25 requests/s, 243/250 requests commit and terminal
p99 is 9.396 seconds. The service target fails. This is a left-censored overload observation:
there is no passing lower rate and no interpolated capacity knee. Higher offered rates stop by
protocol. Neither sub-50-ms p99 nor 500 matches/s is established.

The live matching control measures 25 requests per policy at 5/s with 100 drivers. Both generators
are valid: greedy terminal p99 is 9.68 ms and batch 1268.04 ms. The 500 ms batch window and cold
solver startup are included. These sequential short controls are exploratory, not isolated
hardware or calibrated economic evidence. Spike reports include idle supply, conditional pickup
ETA, preceding-minute completions and potential demand not yet committed. Every index reports
recall and precision 1.0 for the sampled queries; query/update costs remain in the receipts.

At this earlier checkpoint, the functional implementation existed but the bracketed capacity
gate was not met. The completed capacity closure above supplies the missing valid passing/failing
evidence. Distributed shards and production readiness remain outside the laboratory's claims.
