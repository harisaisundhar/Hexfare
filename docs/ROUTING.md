# Frozen road-network routing

Hexfare can replace chord-distance pickup costs and linear movement with a local directed road
model. Dispatch, simulation, replay and reduction bind the exact graph/profile fingerprint.
No network requests occur inside the dispatcher or a recorded run.

## Offline walkthrough

The following inputs are hand-authored MIT fixtures, not observed roads/travel-time validation:

```sh
uv run hexfare import-roads examples/roads.osm --out data/cache/roads.json
uv run hexfare sim --road-graph data/cache/roads.json --drivers 3 --riders 8 --seconds 30 \
  --bundle --out artifacts/road-run
uv run hexfare replay artifacts/road-run
uv run hexfare view artifacts/road-run
```

`research --road-graph data/cache/roads.json` runs the same paired policy workflow on that frozen
model. `historical <dataset>` accepts the same road options. `--slowdown 1.5` explicitly scales road
and delay costs; `--max-snap-m 60` bounds the raw-position access connectors. A calibrated profile
cannot be silently overridden by either option.

Synthetic road workloads seed fleet/pickup/destination nodes on the graph and avoid identical
synthetic pickup/dropoff positions. Historical coordinates stay unchanged. All arms within a pair
share graph/profile and potential-demand/fleet draws. Comparing a road study with a proxy study
does not automatically establish a paired comparison, because their supply initialization differs.

## Import and source scope

`import-roads` accepts OSM XML up to 16 MiB, producing an embedded graph capped at 2 MiB, 10,000
nodes and 20,000 directed edges. `fetch-roads --bbox WEST SOUTH EAST NORTH --out data/cache/map.osm`
can request a small roads-only Overpass extract; `--source map` uses the main OSM map API. Requests
are explicitly bounded; an unavailable remote service returns an error rather than retrying forever.
Local XML remains fully supported without network access. Include a geographic buffer around the
evaluation region: legal one-way detours may leave a small crop. Building-heavy map API responses
can exceed the download cap; the roads-only query avoids downloading buildings.

The importer keeps source SHA-256, download query/bounds when available, counts and attribution.
It clips downloaded graph segments to their declared bounds. Current OSM snapshots are not
reconstructions of the road network on a historical trip date. Keep raw extracts and derived OSM
graphs outside Git. OSM-derived data retains [OpenStreetMap attribution and ODbL notices](https://www.openstreetmap.org/copyright);
the project source license does not replace the data license.

The motorcar profile includes selected road classes, explicit access precedence and one-way/reverse
directions. It caps assumed road-class speeds by parsed numeric km/h or mph limits. Unknown speed
notations, barriers and unsupported directional/conditional way access/speed rules exclude affected
ways/segments. Ordinary lane-count/turn-lane annotations are not mistaken for directional road access.

Supported node-via `no_*` and `only_*` turn restrictions enter turn-state routing. Recognized
conditional turn restrictions are conservatively applied at all times; conditions are not evaluated
against a clock. Multiple only-rules intersect. Generic motorcar exemptions are honored; bus/taxi
exemptions do not exempt this generic motorcar model. Unsupported relation structures, including
via-way restrictions, exclude referenced ways. These conservative rules can reduce coverage.

## Cost, snapping and movement contracts

Positions snap to the nearest physical road segment within the explicit distance cap. Sources
start part-way along allowed directed arcs; destinations terminate part-way along allowed arcs.
Reverse travel on a one-way segment must take a connected permitted detour. Junction endpoints
can enter outgoing edges, with incoming-way state retained for subsequent turn restrictions.

Shortest-time Dijkstra uses `(previous node, current node, incoming way)` states and deterministic
queue ordering. Assumed moving speeds, fixed signal/turn/U-turn delays and a frozen slowdown factor
produce integer microsecond costs. Access connectors have a separate speed and do not inherit the
road slowdown. A connector is a declared local position-to-road approximation, not measured driving
geometry. The model is for local extracts up to half a degree across, not global/dateline routing.

The existing H3/chord radius remains a declared eligibility prefilter. Eligible candidates are ranked
by directed road travel time under both greedy and batch policies. An unreachable route is omitted;
there is no implicit haversine fallback. Unavailable occupied routes are recorded as
`route_unavailable` in the all-potential-demand denominator, and do not contribute to surge pressure.
Routing query/cache counters are diagnostics, not a replacement for those demand coverage counts.

Pickup movement follows the selected road path and its weighted moving/dwell segments, using the
quoted pickup duration. Synthetic occupied time defaults to the road model; historical occupied
time defaults to the observation. `--occupied-time model` explicitly changes that assumption.
With observed occupied time, path weights are rescaled to the observed total; they are not measured
signal waits or GPS trajectories. Identical historical endpoints do not reveal a driven loop and
can produce a stationary geometry proxy while retaining observed occupancy.

The inspector draws street context and both route legs, shows data attribution and labels the
travel-time model. Route geometry is sampled to 128 points per leg for inspection; actual movement
uses the full weighted path. At most 5,000 unique road segments are drawn as background context.
Road frames sample up to 32 vehicles to bound geometry payloads independently of the complete fleet
and trace; global counters still describe the full run. Proxy frames retain their 500-vehicle cap.

## Calibration and evaluation

`evaluate-travel --road-graph GRAPH --training TRAINING --evaluation EVALUATION --profile PROFILE
--out REPORT` compares the frozen fit with its baseline on a separate, non-overlapping time window.
It validates the training dataset identity and reports unavailable routes alongside conditional errors.

```sh
uv run hexfare import-tlc examples/road-trips.csv --start 2015-01-23T18:00:00 --seconds 240 \
  --out data/cache/road-trips.json
uv run hexfare calibrate-travel --road-graph data/cache/roads.json \
  --dataset data/cache/road-trips.json --out artifacts/travel-profile.json
uv run hexfare historical data/cache/road-trips.json --road-graph data/cache/roads.json \
  --travel-profile artifacts/travel-profile.json --out artifacts/calibrated-road-run
```

The example trip times were constructed to demonstrate fitting mechanics; their small error is not
scientific evidence. For real work use independently selected training/evaluation dates and a
sufficiently buffered graph. `fetch-tlc --bbox` can require both observed endpoints inside a region;
the source receipt records this selection and any ordered-prefix cap.

Calibration sorts stable row IDs by SHA-256 of seed/ID, samples at most 1,000 rows, and assigns 70%
to training. Targets do not determine split membership. It requires at least three routed training
trips and one routed held-out trip. After subtracting fixed access time, the median observed/base
road-time ratio determines a slowdown constrained to `[1,10]`. No held-out target enters fitting.
The receipt binds graph, dataset, split IDs, profile, coverage, held-out absolute/percentage errors
and a checksum. Insufficient routed data produces an explicit error, not a fabricated profile.

The fit uses occupied trips, not observed request-to-pickup journeys. It does not establish pickup
ETA calibration, live traffic or real-world policy performance. Each leg re-snaps independently;
vehicle heading and inter-leg turn constraints are not inferred from position-only observations.
Report unavailable/zero-road-time
trips as well as conditional error. Small crops and GPS-to-road ambiguity can dominate coverage;
do not quietly enlarge snapping distances or drop failed routes to improve reported accuracy.

## Reproducibility and bounds

Road input is a pure travel-model binding in the dispatch core. Graph/profile data travels in
successful run summaries and failure `routing.json`/recipes; replay needs no map server or raw XML.
Execution provenance covers the routing implementation. Reduction changes root masks while keeping
the graph/profile fixed. Road budget exceptions are captured/replayed as infrastructure outcomes,
and remain excluded from minimization targets.

Each route has a bounded settled-state search; exhaustion raises rather than returning fake
unreachability. Route and snap caches are bounded and do not change answers. Embedded road recipes
must fit the existing worker input budget. Studies retain their child-process wall deadlines.

Lane-level routing, full conditional/via-way restriction evaluation, reliable historical map
reconstruction, calibrated time-varying traffic, regional-scale acceleration and navigation-grade
map matching remain extensions. This model is not navigation guidance.
# Complete-way coverage

`import-roads --retain-complete-ways` retains supplied way nodes beyond the requested crop.
Access restrictions and barriers still apply. The receipt distinguishes requested bounds from
the geometry envelope; neither envelope nor a larger graph guarantees connectivity. Use the
same graph for fitting and independent-date evaluation; profile fingerprints cannot be mixed.

