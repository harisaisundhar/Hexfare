# Sharding, membership, forwarding and cross-shard coordination

*Research axis for Hexfare technical study — 2026-11-28*

---

## Findings

### Rendezvous (HRW) hashing of H3 res-6 cells versus ring and static range maps

Hexfare’s starting design maps each driver’s shard owner from the H3 **resolution-6 parent cell** (a 64-bit cell id used as the partition key) onto a small fleet of shard processes via rendezvous / highest-random-weight (HRW) hashing. Thaler and Ravishankar define HRW as: for object *O* and servers *S₁…Sₙ*, assign weight *wᵢ = h(O, Sᵢ)* and place *O* on the server with maximum weight; adding or removing one server remaps only the keys that previously won on that server, which is the classic “minimal disruption” guarantee for *k = 1* placement ([Thaler & Ravishankar, CSE-TR-316-96](https://www.eecs.umich.edu/techreports/cse/96/CSE-TR-316-96.pdf) (accessed 2026-11-28, confidence: High, tier: Primary); [IEEE/ACM ToN 1998](https://www.microsoft.com/en-us/research/publication/using-name-based-mappings-increase-hit-rates/) (accessed 2026-11-28, confidence: High, tier: Primary)).

Uber’s production geospatial dispatch stack instead used **consistent hashing on a ring** with many virtual replica points per physical node (FarmHash, red-black tree, default 100 replicas per host in Ringpop’s Node implementation at `ringpop-node/lib/ring/index.js`, commit `c36ee261a33c66c04c816afb9b69dde192837324`) ([Ringpop architecture docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) (accessed 2026-11-28, confidence: High, tier: Primary); clone path `ringpop-node/lib/ring/index.js`). Ring lookup is *O(log n)* in the number of replica points on the ring, while HRW is *O(S)* in the number of shard servers *S* because every candidate must be scored. Lamping and Veach’s **jump consistent hash** offers *O(ln n)* lookups with no ring storage, but keys must map to sequentially numbered buckets 0…*n−1*, not arbitrary host names—so it fits “shard index” indirection, not direct rendezvous to `{host:port}` labels ([arxiv:1406.2294](https://arxiv.org/pdf/1406.2294) (accessed 2026-11-28, confidence: High, tier: Primary)).

A **static range map** (pre-partitioned cell lists or Uber’s early “shard by city” model) gives *O(1)* lookup but lousy elasticity: any shard count change forces bulk reassignment unless operators manually rebalance cells ([InfoQ on Uber’s marketplace rewrite](https://www.infoq.com/news/2015/03/uber-realtime-market-platform/) (accessed 2026-11-28, confidence: Medium, tier: Established); [Josh Clemm scaling history](https://www.joshclemm.com/writing/a-brief-history-of-scaling-uber/) (accessed 2026-11-28, confidence: Medium, tier: Low)).

**This suggests** that for Hexfare’s hypothesized scale—on the order of 10² moving shard processes, not thousands of cache nodes—HRW over res-6 cell ids is a defensible default: implementation is a few lines in `core/shardmap.py`, weighted shards are trivial (duplicate server ids in the candidate list per Thaler 1996), balance is excellent in expectation, and only ~1/*S* of cells move when *S* changes. The cost is *S* hash evaluations per GPS tick (1 Hz × 10K drivers × *S*); at *S* ≈ 32–128 and modern hashing, that cost should be measured in the simulator (`bench/`) rather than assumed away. A ring (Ringpop style) becomes attractive if *S* grows into the hundreds **and** hot-path lookup dominates; jump hash plus a level of indirection (`shard_id → host`) is the memory-frugal variant Lamping recommend for storage shards ([arxiv:1406.2294](https://arxiv.org/pdf/1406.2294) (accessed 2026-11-28, confidence: High, tier: Primary)). Static range maps remain useful only for frozen demos or operator-curated metro layouts, not for elasticity tests in `sim/faults.py`.

At res-6, an average H3 hex edge is about **3.72 km** ([Uber H3 restable](https://github.com/uber/h3/blob/master/website/docs/library/restable.md) (accessed 2026-11-28, confidence: High, tier: Primary)), so the shard key changes when a driver crosses a multi-kilometre cell boundary—handoffs are infrequent at highway speeds but matter at urban crawl. Fine-grained matching (inner `core/index.py`) should use finer H3 resolutions *inside* the owning shard; the res-6 key is purely an ownership partition, analogous to Uber’s ~3.31 km² S2 cells in the InfoQ account ([InfoQ](https://www.infoq.com/news/2015/03/uber-realtime-market-platform/) (accessed 2026-11-28, confidence: Medium, tier: Established)).

### Membership, SWIM, and whether v0.1 needs gossip

Ringpop couples **SWIM gossip** (ping / indirect ping, infection-style dissemination) with ring checksums so forwarding endpoints refuse work while membership views diverge, then retries with **reroute** when the ring stabilizes (`ringpop-go/forward/request_sender.go` `AttemptRetry` / `RerouteRetry`, commit `dc480c0aeadc0ae3dfe1c10b47024250014b6aa9`) ([Ringpop architecture docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) (accessed 2026-11-28, confidence: High, tier: Primary); clone `ringpop-go/forward/request_sender.go`). Hashicorp **memberlist** likewise implements SWIM but extends it with **suspicion timers** that accelerate failure declaration as independent nodes corroborate a suspect state (`memberlist/suspicion.go`, commit `5cd2c4b0fb09caea5de03aae1adb9c36374ef3e0`) and documents further **Lifeguard** extensions in a separate paper linked from `memberlist/README.md` ([memberlist README](https://github.com/hashicorp/memberlist) via clone (accessed 2026-11-28, confidence: High, tier: Primary); [Lifeguard arXiv:1707.00788](https://arxiv.org/abs/1707.00788) (accessed 2026-11-28, confidence: Medium, tier: Primary)).

**This implies** full SWIM is justified when shards join and leave without a control plane, or when random clients must land on any shard and rely on in-process forwarding (Ringpop’s “handle or forward” pattern at `ringpop-go/ringpop.go` `HandleOrForward`). For Hexfare **v0.1**, a **versioned static shard map** (JSON from `core/shardmap.py`, fetched once by smart clients and peer processes) is enough to run the simulator and laptop benchmarks: clients connect directly to the WebSocket owner, and `server/peer.py` uses the same map for halo RPCs. Gossip becomes necessary when `sim/faults.py` must inject process death without restarting clients, or when an HTTP bootstrap service is deliberately omitted. Defer memberlist/SWIM to v0.2+ unless failure injection requires sub-second owner discovery.

### Forwarding topology: smart client versus gateway versus broker

Uber’s geospatial tier kept **ephemeral state on shard workers** and used Ringpop so a request hitting the wrong node was **forwarded once** to the owner before user handlers ran ([Uber Ringpop blog](https://www.uber.com/us/en/blog/ringpop-open-source-nodejs-library/) (accessed 2026-11-28, confidence: High, tier: Primary)). Ringpop caps forwarding loops by marking already-forwarded RPCs (`forward/forwarder.go` `SetForwardedHeader` / `DeleteForwardedHeader`, commit `dc480c0aeadc0ae3dfe1c10b47024250014b6aa9`).

By contrast, **message brokers** add at least one extra network crossing (client → broker → worker) for each interaction ([ZeroMQ brokerless whitepaper](https://wiki.zeromq.org/whitepapers:brokerless) (accessed 2026-11-28, confidence: High, tier: Established); [AOSA ZeroMQ chapter](https://aosabook.org/en/v2/zeromq.html) (accessed 2026-11-28, confidence: Medium, tier: Established)). NATS mitigates WAN chatter with gateway super-clusters and geo-affinity for queue groups, but that architecture targets multi-region replication, not sub-50 ms single-metro matching ([NATS super-clusters](https://docs.nats.io/learn/topologies/super-clusters) (accessed 2026-11-28, confidence: Medium, tier: Primary)).

**This suggests** Hexfare should use a **smart-client + direct WebSocket to owner shard** as the default demo topology (one hop for 1 Hz GPS updates). Optional **stateless gateway** shards that only reroute (Ringpop-like) are a second hop and belong in fault tests, not the happy path. NATS/ZeroMQ brokers are poor fits for the latency hypothesis unless used only for observability side channels.

### Driver handoff across shard boundaries without loss or duplication

Ringpop’s ownership model assumes **the partition key’s home node holds authoritative state**; when the ring changes, retries re-lookup keys (`RerouteRetry`). A **moving driver** is different: the partition key itself changes when GPS maps to a new res-6 parent. Uber’s public materials describe geographic sharding by cell id but do not spell out a client-visible handoff wire protocol ([InfoQ](https://www.infoq.com/news/2015/03/uber-realtime-market-platform/) (accessed 2026-11-28, confidence: Low, tier: Established) — operational detail gap).

**Analysis (synthesis, confidence: Medium):** treat each driver as a state machine with monotonic **`epoch`** (stored in the sans-IO core). While `owner(shardmap, cell) == connected_shard`, ingest GPS in place. When parent cell changes:

1. **Prepare:** new owner accepts `HandoffPrepare {driver_id, epoch, last_seq, snapshot}` idempotently; rejects if `epoch` is stale.
2. **Commit:** old owner sends `HandoffCommit` after final seq for the old cell, or new owner times out and takes over if old owner silent (fencing).
3. **Drain:** old owner drops driver from local `core/index.py` after ACK or lease after commit; new owner becomes sole writer.

**Failure cases:** (a) **Duplicate live writers** if both shards accept GPS after a partition—mitigate with epoch fencing and rejecting `epoch` not equal to core’s current. (b) **Lost driver** if prepare succeeds on new shard but commit never arrives and client still speaks to old WebSocket—client must re-fetch shard map on `HandoffRedirect` or cell-change event from either side. (c) **Flapping at border**—hysteresis: require *N* consecutive ticks in the new cell or minimum dwell time before handoff (tunable in `sim/world.py`). (d) **In-flight matches** spanning the handoff—reservation leases (below) must name `driver_id` + `epoch` so a reserve on the old shard expires when epoch advances.

Ringpop’s checksum mismatch + retry pattern is the analog for **ring membership** divergence during handoff, not for mobile partition-key change ([Ringpop architecture docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) (accessed 2026-11-28, confidence: High, tier: Primary)).

### Halo / ghost width for k-ring pickup search at shard edges

HPC **stencil halos** copy bordering owned values into ghost buffers before local computation; PETSc’s `DMDA` documents the pattern: global vector → `DMGlobalToLocal` fills ghost (halo) points, compute locally, optionally `DMLocalToGlobal` ([PETSc manual: vectors and parallel data](https://petsc.org/release/manual/vec/) (accessed 2026-11-28, confidence: High, tier: Primary)). The halo **width in cells** equals the stencil radius in grid steps.

For Hexfare, if pickup search uses an H3 **k-ring** (or gridDisk) at matching resolution *rₘ*, cross-shard visibility requires each owner to mirror **driver summaries** for every res-6 cell in its shard **plus** a halo of parent cells thick enough that any pickup disk centered up to distance *R* from an interior point still sees real drivers whose authoritative home lies across the border. A conservative bound at the res-6 partition layer: include all res-6 neighbors within ⌈*R* / *d*₆⌉ hops, where *d*₆ ≈ 3.72 km average edge ([H3 restable](https://github.com/uber/h3/blob/master/website/docs/library/restable.md) (accessed 2026-11-28, confidence: High, tier: Primary)). Example: *R* = 5 km urban pickup ⇒ **2-ring** of adjacent res-6 cells (two edges ≈ 7.4 km span) is a starting hypothesis—must be validated against the actual k-ring or distance filter in `core/matcher.py`.

**Staleness:** bound ghost driver positions by `T_stale ≤ T_peer_period + RTT_p99 + processing_skew`, where `T_peer_period` is the `server/peer.py` halo push interval (PETSc explicitly allows overlapping communication with computation between `Begin`/`End` ([PETSc manual](https://petsc.org/release/manual/vec/) (accessed 2026-11-28, confidence: High, tier: Primary)). Ghost entries should carry **`as_of_seq` or wall-time**; matcher must treat stale ghosts as lower priority than fresh locals. No sources found for a ride-hailing-specific halo SLA; borrow HPC’s “ghosts are read-only hints, owner is source of truth.”

### Reserve-at-owner with leases and cross-partition booking

Gray and Cheriton define a **lease** as a time-bounded grant giving the holder controlled read/use of cached data; after expiry, the server may serve others without consulting a dead holder ([Gray & Cheriton leases, SIGOPS 1989 / Stanford TR](http://i.stanford.edu/pub/cstr/reports/cs/tr/90/1298/CS-TR-90-1298.pdf) (accessed 2026-11-28, confidence: High, tier: Primary)). Shapiro et al.’s **reservation / purple** protocol generalizes leases for geo-replicated booking: acquire reservation (lease), execute locally, release or time out ([Escrow/DCC 2013 PDF](https://www.lip6.fr/Marc.Shapiro/papers/2013/escrow-DCC-2013.pdf) (accessed 2026-11-28, confidence: Medium, tier: Primary)). Google’s optional booking **CreateLease** API mirrors product practice: partner holds slot until `lease_expiration_time`, then `CreateBooking` consumes the lease ([Google Actions Center lease spec](https://developers.google.com/actions-center/reference/grpc-api-v2/lease-specification) (accessed 2026-11-28, confidence: Medium, tier: Primary)).

**This suggests** `core/reserve.py` implement **reserve-with-lease** on the **driver owner shard** (not the rider’s): rider’s shard sends `ReserveDriver {driver_id, epoch, ttl}` RPC to owner; owner records lease `{holder_shard, expire_mono, reservation_id}` in the sans-IO core; confirm or reject. Match completion `CommitReserve` or timeout `Release`.

**Failure modes:** (1) **Owner crash** after grant—lease must expire so driver returns to pool; no indefinite ghost holds. (2) **Clock skew**—use **monotonic deadlines at owner** only; clients see `expires_at` derived from owner clock plus margin Δ (Gray argue short leases limit fault impact ([Gray & Cheriton](http://i.stanford.edu/pub/cstr/reports/cs/tr/90/1298/CS-TR-90-1298.pdf) (accessed 2026-11-28, confidence: High, tier: Primary)). (3) **Duplicate reserve**—idempotent `reservation_id`; second reserve for same `driver_id` while lease active returns `AlreadyReserved`. (4) **Cross-shard match** with driver ghost visible but owner elsewhere—reserve RPC **must** hit owner; ghost is search-only. (5) **Partition during commit**—if holder cannot reach owner before TTL, owner expires lease and may accept a newer reserve with higher epoch (fencing).

Full **two-phase commit** across shards (prepare all participants, then commit) remains the strong fallback when lease proves insufficient ([Martin Fowler 2PC pattern](https://martinfowler.com/articles/patterns-of-distributed-systems/two-phase-commit.html) (accessed 2026-11-28, confidence: Medium, tier: Established))—likely too heavy for v0.1 p99 unless `sim/minimize.py` proves false positives; start with single-owner lease + at-most-once commit idempotency.

---

## Per-source table

| Source | What it does | Idea worth borrowing | Licence (verified) | Where in Hexfare |
|--------|----------------|----------------------|-------------------|------------------|
| [Thaler & Ravishankar CSE-TR-316-96](https://www.eecs.umich.edu/techreports/cse/96/CSE-TR-316-96.pdf) | Defines HRW / rendezvous placement | `max_s h(cell_id, shard_id)` owner lookup; minimal remap on shard add/drop | Academic report (public) | `core/shardmap.py` |
| [Lamping & Veach arXiv:1406.2294](https://arxiv.org/pdf/1406.2294) | Jump consistent hash | Optional inner `shard_id` layer if shard count is huge | Open access paper | `core/shardmap.py` (fallback) |
| `uber/ringpop-go` @ `dc480c0…` `ringpop-go/ringpop.go` | Handle-or-forward RPC | One-hop reroute; don’t double-forward (`forward/forwarder.go`) | MIT (`LICENSE` in clone) | `server/shard.py` optional proxy |
| `uber/ringpop-node` @ `c36ee26…` `ringpop-node/lib/ring/index.js` | Consistent hash ring + replicas | Replica-point ring if HRW CPU bound at high *S* | MIT | `core/shardmap.py` alt impl |
| [Ringpop architecture docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) | SWIM + checksum + retry | Refuse/reroute while shard map version disagrees | Docs (Uber) | `server/peer.py`, `sim/faults.py` |
| `hashicorp/memberlist` @ `5cd2c4b…` `memberlist/suspicion.go` | SWIM + suspicion/Lifeguard | Accelerated failure detection before marking shard dead | MPL-2.0 (`LICENSE` in clone) | Future `server/shard.py` membership |
| [InfoQ Uber marketplace](https://www.infoq.com/news/2015/03/uber-realtime-market-platform/) | Dispatch scale narrative | Geospatial index + cell id as shard key | Editorial | `data/tlc.py`, `core/index.py` |
| [Uber Ringpop blog](https://www.uber.com/us/en/blog/ringpop-open-source-nodejs-library/) | Geo state on workers | Ephemeral driver state on shard, not RDBMS | Corporate engineering blog | `server/shard.py` |
| [H3 restable](https://github.com/uber/h3/blob/master/website/docs/library/restable.md) | Res-6 edge/area | Handoff frequency + halo hop count | Apache-2.0 (H3 repo) | `core/shardmap.py`, `sim/world.py` |
| [PETSc vec manual](https://petsc.org/release/manual/vec/) | Ghost/halo exchange | Periodic peer halo push + `as_of` metadata | Docs (Argonne) | `server/peer.py`, `core/index.py` |
| [Gray & Cheriton leases](http://i.stanford.edu/pub/cstr/reports/cs/tr/90/1298/CS-TR-90-1298.pdf) | Lease semantics | Short TTL reserve at owner | Academic | `core/reserve.py` |
| [Shapiro escrow 2013](https://www.lip6.fr/Marc.Shapiro/papers/2013/escrow-DCC-2013.pdf) | Reservation leases for booking | Reserve → local execute → release/timeout | Academic | `core/reserve.py`, `core/matcher.py` |
| [Google lease spec](https://developers.google.com/actions-center/reference/grpc-api-v2/lease-specification) | Product lease hold | Idempotent create/consume lease | Google developer docs | `core/reserve.py` API shape |
| [ZeroMQ brokerless](https://wiki.zeromq.org/whitepapers:brokerless) | Broker vs P2P | Avoid broker on hot GPS path | Community whitepaper | `load/`, client design |
| [NATS super-clusters](https://docs.nats.io/learn/topologies/super-clusters) | Multi-cluster messaging | Not v0.1 hot path; maybe metrics bus | NATS.io docs | `server/metrics.py` (optional) |
| [Martin Fowler 2PC](https://martinfowler.com/articles/patterns-of-distributed-systems/two-phase-commit.html) | Distributed commit pattern | Fallback if lease fencing fails tests | Editorial pattern catalog | `sim/invariants.py` |

---

## Recommendations

### Topology (fewest hops, demo-friendly)

Use a **smart client** (simulator actors in `sim/swarm.py`, web clients in `web/`) that downloads a **versioned shard map** from `core/shardmap.py`, computes HRW owner per res-6 cell locally, and opens a **single WebSocket** to `server/shard.py` for 1 Hz GPS—**one network hop**. Cross-shard matching uses **direct peer links** in `server/peer.py` for halo refresh and owner-directed `ReserveDriver` RPCs (**one extra hop only when matching touches a foreign owner**, not on every tick). **No NATS/ZeroMQ broker** on the hot path ([ZeroMQ brokerless](https://wiki.zeromq.org/whitepapers:brokerless) (accessed 2026-11-28, confidence: High, tier: Established)). **SWIM / memberlist not required for v0.1** if the shard map is static and version-bumped only via simulator or config reload; add gossip when `sim/faults.py` kills shards without client restart.

### Hashing

**Keep HRW on res-6 cell id → shard id** for v0.1. Measure lookup cost in `bench/`; switch to ring or jump-hash indirection only if profiling shows HRW dominates p99. Avoid static range maps except frozen TLC fixtures in `data/tlc.py`.

### Handoff protocol (with failure cases)

**Epoch-gated three-phase handoff** (prepare on new owner, commit/drain on old, client redirect) with border **dwell hysteresis**. Failures: duplicate writers (fence with epoch), lost client (redirect + map refresh), flapping border (dwell), dangling match (tie reserves to epoch).

### Halo width

Start with **1-ring res-6 neighbors** for halo replication; increase to **2-ring** when pickup radius *R* > ~1.3× res-6 edge (~5 km) or when k-ring at matching res extends past one parent hop. Publish **`as_of`** on ghost drivers; reject ghosts older than `T_stale` in `core/matcher.py`.

### Lease protocol

**Owner-granted reserve** with monotonic owner deadline, idempotent `reservation_id`, automatic expiry on owner crash or TTL. Cross-shard: search local + ghosts, **always reserve on owner**. Duplicate reserve → `AlreadyReserved`. Skew → owner clock authoritative, client margin Δ.

---

## Risks

1. **HRW per-tick cost at 10K × 1 Hz × many shards** may dominate Python CPU unless `core/shardmap.py` caches owner per cell until map version changes (confidence: Medium—needs `bench/` measurement).

2. **Handoff at res-6 borders without production Uber protocol detail** risks duplicate or missing drivers under partition; invariants in `sim/invariants.py` must aggressively fuzz epoch fencing (confidence: Medium).

3. **Ghost staleness** can cause visible “phantom nearby driver” UX or missed matches if `server/peer.py` interval is too slow vs. 50 ms matching budget (confidence: Medium).

4. **Lease expiry vs. slow cross-shard RPC** can double-book if p99 peer latency exceeds TTL; TTL must be tuned from measured peer RTT, not wall-clock wishes (confidence: High given Gray & Cheriton short-lease model).

5. **Deferring SWIM** means clients with stale shard maps after shard replacement will black-hole until refresh—acceptable for v0.1 static demos, dangerous if elasticity is showcased without a map push mechanism (confidence: High).

---

## Conflicts and Gaps

**Sources disagree:** Lamping & Veach argue jump hash **outperforms** Karger-style rings on balance and remap efficiency ([arxiv:1406.2294](https://arxiv.org/pdf/1406.2294) (accessed 2026-11-28)), while Uber operational practice standardized on **consistent hashing rings** in Ringpop ([Ringpop docs](https://ringpop.readthedocs.io/en/stable/architecture_design.html) (accessed 2026-11-28)). Likely difference: Uber needed arbitrary host identities and mature forwarding; jump hash prefers numeric bucket ids. **Using HRW as Hexfare’s baseline** is conservative on implementation complexity and remap behavior, not proven fastest at Uber’s historic scale.

**Gaps:** No primary source found for Uber’s **exact driver handoff wire protocol** when S2/H3 cells change—only cell-based sharding narrative ([InfoQ](https://www.infoq.com/news/2015/03/uber-realtime-market-platform/) (accessed 2026-11-28)). **No ride-hailing halo SLA** found; PETSc/HPC ghosts supply the analogy only. **Lifeguard** extensions are documented for memberlist but were not fully traced in Go Ringpop’s embedded SWIM (`ringpop-go/swim/`) in this pass—failure-timing constants for Hexfare remain TBD from `sim/faults.py` experiments. Hexfare module files listed in the study charter (`core/shardmap.py`, etc.) are **design targets** not yet present in the repo tree examined on 2026-11-28.

> **Conflicts noted:** Ring vs jump hash (above). **Gaps:** Uber handoff protocol, halo SLA, Lifeguard parity in Ringpop vs memberlist.