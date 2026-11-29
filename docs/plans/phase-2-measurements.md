# Phase 2 implementation and measurement ledger

## Active capacity closure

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
to let network writers drain while preserving FIFO mutation order. Oracle tests compare nearest selection against the complete exact-distance query,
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

Final measurements and verification are pending below; this section will be closed only on the
required evidence. The original distributed-shard scope remains explicitly deferred by the
single-authority design decision.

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

The single-authority Phase 2 implementation and exploratory measurement pass is complete.
The original stronger exit of a bracketed capacity knee is **not met**; it remains an explicit
performance follow-up, as do distributed shards. This closeout does not reclassify either as
implemented or claim production readiness. The user's acceptance of poor scores allows recording
negative measurements without treating a performance target as a functional implementation gate.
