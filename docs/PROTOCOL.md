# Local protocol

The server speaks UTF-8 JSON over WebSockets at `ws://127.0.0.1:8787`.
It is a local laboratory protocol, without user authentication or external deployment support.
Messages are limited to 16 KiB. The server rejects unknown command fields and malformed types.

Each new connection first receives:

```json
{"type":"Hello","schema_version":1,"run_id":"server-generated","ephemeral":true}
```

`Hello` also supplies the authority's `environment` fingerprint and matching `policy`. Load
workers retain these separately from their own runtime metadata and reject a changed authority
during fleet setup. `Pong` echoes the ping `seq` and the server's `applied_seq`; benchmark RTT
samples count only acknowledged applied sequences. These additive fields preserve version 1.
`Hello.authority_epoch` is an integer for the optional durable authority and `null` for
ephemeral serving. In durable mode, `ephemeral` is false. Every durable outbound frame
also carries `run_id`, `shard_id`, `authority_epoch` and `placement_version`. The reference
client can retain an `AuthorityFence` across reconnects and reject older placement/epoch
frames. Endpoint discovery and the peer protocol remain pending.

Dedicated benchmark processes disable transport keepalive pings because they exercise the
application GPS/Pong cadence directly. Normal serving retains transport keepalives. Warmup
freezing is available only through the local managed benchmark process lifecycle; there is no
wire command that changes GC policy.

Every command echoes that run ID and uses this envelope:

```json
{"schema_version":1,"run_id":"server-generated","type":"Register","data":{"driver_id":"d1","lat":40.755,"lon":-73.985}}
```

A driver connection registers once. `Registered` returns a server-generated integer session.
Later commands on that connection must use its driver ID and session. Registering the same driver
on a new connection fences the previous session and preserves any active assignment.

Driver commands and their data:

- `Register`: `driver_id`, `lat`, `lon`.
- `Ping`: `driver_id`, `session`, increasing integer `seq`, `lat`, `lon`.
- `Accept`: `driver_id`, `session`, `hold_id`, boolean `accepted` (default true).
- `Complete`: `driver_id`, `session`, `assignment_id`.

An `Offer` contains its hold ID, request ID, driver/session, expiry in actor microseconds, and
predicted pickup milliseconds. Accepting it yields `Assigned`. The driver must complete the exact
assignment; disconnecting or pinging does not release it. A declined or expired hold can cause the
request to try another driver.

Rider connections bind their identity with their first command:

```json
{"schema_version":1,"run_id":"server-generated","type":"Ride","data":{"request_id":"r1","rider_id":"rider1","lat":40.755,"lon":-73.985,"patience_us":5000000}}
```

`Cancel` takes `request_id` and `rider_id`. Driver and rider roles cannot be mixed on one connection.
The server returns `Result` with `request_id`, `status`, `assignment_id` and `assignment_status`.
`searching` and `offered` are pending; `committed` is a terminal matching decision whose assignment
then has its own lifecycle. Other terminal decisions include `no_supply`, `deadline_exceeded`,
`cancelled`, `unavailable`, `rejected` and `conflict`.

A retry uses the same ID and identical payload. Reusing the ID with a changed payload is a conflict.
If a response is lost, retry the original request to learn its outcome. A timeout is not evidence
that no assignment exists. All outcomes are retained for the bounded run.

An observer connection sends `{"type":"Subscribe","run_id":"server-generated"}`. It receives
coalesced full `Snapshot` messages, with a run ID and actor event sequence. Snapshots limit recent
request/assignment history to 500 entries; they are inspection views, not a complete event log.
An observer cannot issue domain commands.

The demo and bench commands include reference clients. A new server starts a new world and run ID.
Standalone ephemeral serving starts a fresh world. Durable and cluster modes reconcile
through preserved assignment identities and request retries as described below.

## Local cluster protocol

`cluster-serve` uses a loopback gateway and inherited OS pipes to its shard workers.
Gateway exclusion uses an OS file lock on the canonical ledger path. This mode is
limited to processes sharing one machine and SQLite WAL; it does not replicate the
ledger across machines. Shard membership is pinned and changes require migration.

Critical cluster frames carry `effect_id: [ingress_sequence, ordinal]` together with
`shard_id`. After processing an effect, a connected actor sends
`{"type":"AckEffect","run_id":"...","shard_id":"s0","effect_id":[1,0]}`.
The worker checks the recipient identity before acknowledging the durable record.
Delivery is at least once: consumers must deduplicate stable effect IDs and perform
idempotent assignment actions. Socket delivery alone never acknowledges an effect.
Reconnect and register (drivers) or retry the same Ride (riders) to replay pending
effects. Reference clients acknowledge effects and deduplicate within the connection.
They reconcile a preserved assignment from `Registered.assignment_id` after reconnect.

On a declined or exhausted offer, global retry first proves the previous executor
has a terminal request with no hold or assignment. Only then can its executor record
move to another shard. An uncertain timeout returns `shard_unavailable`; retry the
original request. Worker supervision terminates a timed-out worker and replays its log.

## Local observability

The serving inspector's HTTP listener exposes `GET /metrics` in Prometheus text format. It reports
processed transitions, slow-consumer disconnects, connection count, ingress depth, retained drivers
and requests, plus cumulative ingress-wait and transition-time histograms in seconds. Ingress wait
includes producer backpressure before queue insertion. Transition timing includes effect routing.
Scrapes are observational and do not participate in dispatch invariants. All listeners remain local.
