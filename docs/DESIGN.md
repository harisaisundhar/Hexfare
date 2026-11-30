# Dispatch design

Phase 3 adds a local multi-process cluster around durable dispatchers, a serialized
gateway coordinator, epoch-fenced placement and acknowledged effects. See the
[completion audit](plans/phase-3-completion-audit.md) for its safety boundaries.
The single-authority semantics below remain the worker domain contract.

The current implementation is the first single-authority increment of the revised architecture.
One mutable dispatcher owns all obligations. It accepts typed commands and an integer monotonic
time, and returns ordered effects. It has no sockets, async tasks, wall clock or global RNG.
The simulator and asyncio server drive this same object.

## Commit and retry rules

An eligible driver may have one hold. The hold names the request, driver session and expiry.
Acceptance must identify that exact live hold, with `now < expiry`. Acceptance creates an
assignment and removes the hold. A reservation timer cannot release an assignment.

Driver pings only update location and sequence. Completion or cancellation names an exact
assignment. Re-registering increments the driver session and preserves active assignments;
old sessions cannot change state. A duplicate accepted hold returns its existing assignment.
Duplicate requests return the recorded result; a changed payload under the same ID conflicts.
Outcomes are retained for the bounded run. Requests beyond the run limit are rejected.

Cancellation preserves the committed matching identity while separately marking the assignment
cancelled. A response timeout does not prove that commitment failed. Query by retrying the same
request ID and payload, never by inventing a replacement ride.

## Geography

H3 resolution 9 buckets hold eligible online drivers. Every position update changes coordinates;
bucket membership changes only at a cell crossing. Candidates are exact-radius filtered using
haversine distance and ordered by quantized pickup cost and driver ID. Stale positions are filtered
at query time. ETA is distance / 8 m/s, a declared proxy.

The initial conservative cover scans occupied cell centers and their bounding radii, then filters
points. It avoids an unproven `k=6 means 2 km` assumption. It is a correctness-oriented baseline,
not an optimized global spatial tree. Costs scale with occupied cells. Do not extrapolate it to
large cities without measurement.

## Batch assignment

The optional SciPy adapter minimizes pickup cost after maximizing feasible cardinality. Each rider
has a private unmatched dummy. Its penalty exceeds the maximum total feasible pickup improvement.
Rows, candidates and pending jobs are bounded. Native solving happens outside the actor; results
enter as events and are revalidated against current revisions, deadlines and eligibility.
The window delay counts toward the rider's waiting time. Solver completions are recorded in replay.

## Deterministic simulation

Virtual events are heap ordered by `(time_us, insertion_seq)`. Semantic keyed random draws keep
arrivals and acceptance inputs stable across policies. The simulator includes lost offers, delayed
acceptance, declines and duplicate requests. Trip occupancy includes pickup plus in-trip duration.
The network benchmark deliberately uses a different, explicitly labeled artificial supply model.

The trace hashes canonical ingress/effects and periodic canonical state digests, with a final state
digest. Replay re-executes the ingress tape and checks every row and the final digest. Exact replay
is scoped to compatible code, schema and dependency versions. Different seeds may produce the
same execution; digest uniqueness across seeds is not an invariant.

## Runtime

One ingress consumer serializes transitions. Each connection has a bounded writer queue. Socket
writes do not block the domain actor. Slow command consumers are disconnected; observer snapshots
are coalesced. Timers carry identities so stale deliveries do nothing. Unexpected actor failure
terminates the host. The browser inspector and HTTP assets bind only to loopback.

The protocol uses small validated JSON messages at present. MessagePack, Prometheus, uvloop and
larger-scale loaders remain measured extensions, rather than prerequisites for a working slice.

## Fault boundary

This is an ephemeral synthetic laboratory. A process crash ends the whole world. Every fresh host
has a new run ID and accepts no commands from old runs. It does not recover active trips, replicate
state, or perform automatic failover. Stable driver-ID ownership and query fanout precede any future
geographic handoff; durable commitments and reconciliation precede restart safety claims.

The optional Phase 3 durable mode now replays a local SQLite ingress prefix and restores pending
timers. An explicit takeover increments a shard epoch before replay; old writers fail closed on
their next append. Clients reconnect under a new run ID and retry the original request IDs.
An operator handoff atomically advances placement and epoch in the shared ledger; the new node
replays the same history. A fenced actor cannot expose its uncommitted in-memory state.
This is one-machine process recovery. Peer coordination, client delivery fencing, state migration
and replicated storage remain tracked in the [Phase 3 plan](plans/phase-3-distributed.md).

## Historical research world

Coordinate-era CSV inputs become content-checked trip roots with source-row identities, fixed
arrival offsets, pickup/dropoff coordinates and observed occupied duration. New York timestamp
folds/gaps, geographic bounds, duration/distance/speed ceilings and import limits are explicit.
Official fetches are bounded ordered prefixes, not complete or representative demand windows.

The same world runner drives synthetic and historical recipes. Pickup and occupied legs update
driver pings; the final dropoff ping precedes completion. Idle drivers wait at the last destination.
Straight-line interpolation and haversine pickup ETA are declared proxies, not a road network.
Viewer sampling is separate from per-step replay evidence and does not change core behaviour.

The surge controller now drives an experimental admission model using semantic keyed willingness,
EWMA pressure and rate-limited multipliers. All potential arrivals remain in report denominators.
Paired studies hold potential trips and initial fleet fixed, regenerate policy-dependent descendants,
supervise arms with wall deadlines, replay successful bundles and preserve partial failure receipts.
The price response is uncalibrated; small synthetic or historical-prefix runs support functional
acceptance only. See [the research protocol](RESEARCH.md) for artifact and interpretation contracts.

## Road travel binding

The optional deterministic `TravelModel` port binds a frozen graph/profile fingerprint to the
dispatcher configuration. H3/chord radius remains an eligibility prefilter; greedy and batch
costs use directed shortest travel time. Unavailable routes never inherit a distance/speed cost.
Graph loading and network acquisition occur outside the core. Bounded caches do not change answers.

Segment snapping preserves directed partial edges; turn-state Dijkstra accounts for incoming way,
supported restrictions, assumed speeds and signal/turn delays. Movement uses the same road paths.
The profile is static, avoiding unvalidated time-dependent traffic assumptions. Unsupported rules
reduce coverage conservatively. See [ROUTING.md](ROUTING.md) for limits, source provenance,
calibration separation and the distinction between observed occupied time and modeled pickup ETA.
