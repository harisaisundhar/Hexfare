## Honest latency measurement and open-loop load generation

This axis answers how Hexfare should define, measure, and publish latency under a **10K-driver, 1 Hz GPS, open-loop WebSocket** benchmark on one Apple M3 Max laptop, without flattering tails through coordinated omission (CO). The headline **p99 &lt; 50 ms** claim is a hypothesis to test, not a tuning target.

### Findings

Coordinated omission is the systematic failure mode where a **closed-loop** load generator (send, wait for completion, send again) stops injecting work while the system stalls, so slow periods produce **no samples** and percentiles read like healthy **service times** rather than **response times** the user would feel [Gil Tene QCon slides](https://qconsf.com/sf2015/system/files/presentation-slides/hownottomeasurelatency_nov2015_qconsf.pdf) (accessed 2026-11-28, confidence: High, tier: Primary); [ScyllaDB — On Coordinated Omission](https://www.scylladb.com/2021/04/22/on-coordinated-omission/) (accessed 2026-11-28, confidence: High, tier: Established); [@tyler Treat / Brave New Geek](https://bravenewgeek.com/everything-you-know-about-latency-is-wrong/) (accessed 2026-11-28, confidence: High, tier: Established). Gil Tene’s canonical illustration shows a 100 s stall recorded as a single 100 s sample among 10 000×1 ms samples, yielding ~10.9 ms **mean** and ~1 ms **99.99th percentile** unless corrected or measured from **intended** operation times [Gil Tene QCon slides](https://qconsf.com/sf2015/system/files/presentation-slides/hownottomeasurelatency_nov2015_qconsf.pdf) (accessed 2026-11-28, confidence: High, tier: Primary).

The NSDI 2006 paper *Open Versus Closed: A Cautionary Tale* establishes that **open** arrivals (independent of completions) and **closed** arrivals (only after think time) can differ by **orders of magnitude** in mean response time at the same offered load, and that closed benchmarks **understate open-world tails**—directly relevant when Hexfare emulates continuously arriving drivers and riders [USENIX NSDI’06](https://www.usenix.org/conference/nsdi-06/open-versus-closed-cautionary-tale) (accessed 2026-11-28, confidence: High, tier: Primary); [Marc Brooker — Open and Closed](https://brooker.co.za/blog/2023/05/10/open-closed/) (accessed 2026-11-28, confidence: High, tier: Established). Marc Brooker’s closed `send/wait/record` loop is exactly the anti-pattern; open-loop uses a **fixed schedule** regardless of prior response latency [Marc Brooker — Open and Closed](https://brooker.co.za/blog/2023/05/10/open-closed/) (accessed 2026-11-28, confidence: High, tier: Established).

**wrk2** (Apache 2.0, commit `44a94c17d8e6a0bac8559b53da76848e430cb7a7` in `wrk2`) implements **constant aggregate throughput** (`-R` / `--rate`) and reports latency from the **planned** start time of each operation: `expected_latency_timing = now - expected_latency_start`, where `expected_latency_start = thread_start + (complete_at_last_batch_start / throughput)` (`src/wrk.c`, lines 511–555). It records that value into HdrHistogram with ordinary `hdr_record_value`, not `recordValueWithExpectedInterval`, because the **timestamp anchor** already expands response time to include client-side queueing [wrk2 README](https://github.com/giltene/wrk2/blob/master/README.md) (accessed 2026-11-28, confidence: High, tier: Primary). wrk2 also prints **uncorrected** latency (`-U`) for contrast—the gap between corrected and uncorrected tails is the CO demonstration in the README’s percentile tables [wrk2 README](https://github.com/giltene/wrk2/blob/master/README.md) (accessed 2026-11-28, confidence: High, tier: Primary). The README notes ~**±1 ms** granularity from OS sleep for pacing (`usec_to_next_send` + event loop), which matters when judging sub-50 ms p99 claims on macOS [wrk2 README](https://github.com/giltene/wrk2/blob/master/README.md) (accessed 2026-11-28, confidence: Medium, tier: Primary).

HdrHistogram’s **post-recording** and **at-recording** CO fixes (`recordValueWithExpectedInterval`, `copyCorrectedForCoordinatedOmission`) synthesize missing samples when measured latency exceeds the expected inter-sample interval [HdrHistogram `package-info.java`](https://github.com/HdrHistogram/HdrHistogram/blob/de84b0a7de2378abfc405da503bf4898e84ea98e/src/main/java/org/HdrHistogram/package-info.java) (lines 197–266, repo commit `de84b0a7de2378abfc405da503bf4898e84ea98e`, accessed 2026-11-28, confidence: High, tier: Primary); [HdrHistogram README](https://github.com/HdrHistogram/HdrHistogram/blob/master/README.md) (accessed 2026-11-28, confidence: High, tier: Primary). ScyllaDB/YCSB terminology calls the wrk2-style alternative **intended-operation latency**: `latency = (now - intended_time) + service_time` when the worker sends late but the schedule still “fires” logically [ScyllaDB — On Coordinated Omission](https://www.scylladb.com/2021/04/22/on-coordinated-omission/) (accessed 2026-11-28, confidence: High, tier: Established). **Hexfare should prefer intended-time measurement** (wrk2/Scylla) for client-observed latency and reserve `record_corrected_value` only for replaying **closed-loop** traces or cross-checking, never mixed on the same histogram [HdrHistogram `AbstractHistogram.java`](https://github.com/HdrHistogram/HdrHistogram/blob/de84b0a7de2378abfc405da503bf4898e84ea98e/src/main/java/org/HdrHistogram/AbstractHistogram.java) (lines 489–492, accessed 2026-11-28, confidence: High, tier: Primary).

For **server-side** latency (frame read → offer written), CO at the **client generator** does not distort the histogram if each server handler timestamps at actual read/write boundaries: that interval is **service time** for the matching path. It still excludes network transit and client scheduler queueing, so it **cannot** substitute for client-observed open-loop latency when judging the public p99 claim [ScyllaDB — On Coordinated Omission](https://www.scylladb.com/2021/04/22/on-coordinated-omission/) (accessed 2026-11-28, confidence: High, tier: Established). Publish **both** metrics with distinct names.

HdrHistogram uses exponential **buckets** with linear **sub-buckets** per bucket; resolution is controlled by `numberOfSignificantValueDigits` (e.g. three significant digits ⇒ ≤0.1% quantization within each magnitude band) [HdrHistogram README](https://github.com/HdrHistogram/HdrHistogram/blob/master/README.md) (accessed 2026-11-28, confidence: High, tier: Primary). A configuration with highest trackable ~60 s and 3 significant digits is appropriate for microsecond server paths and millisecond client paths in one family of histograms.

The PyPI **`hdrhistogram`** package (HdrHistogram_py, Apache 2.0, commit `d4e3f22fc0b2d22b70f64f9c2f8d644e9421662c`) exposes `record_value`, `record_corrected_value`, percentile queries, `add`, and V2 **encode/decode** for cross-process merge (`hdrh/histogram.py`, `hdrh/codec.py`). Release **0.10.8** (uploaded 2026-10-12 per PyPI JSON) ships wheels through **cp314** only—**no cp315 wheel** on PyPI (verified 2026-11-28)—but a **local sdist build on Python 3.15.2 succeeded** on this host (`hdrhistogram-0.10.8-cp315-cp315-macosx_26_0_arm64.whl`), so dependency risk is **build-from-sdist** on fresh machines, not algorithmic unavailability (confidence: High for local test; Medium for reproducibility elsewhere). Official tox targets stop at **py314** (`tox.ini` in HdrHistogram_py); **3.15 is ahead of upstream CI** (confidence: High, tier: Primary).

Off-the-shelf WebSocket load tools are poor fits for Hexfare’s **per-connection 1 Hz GPS + separate rider open-loop rate**. **k6** runs one scenario per VU with async handlers—arrivals can be open at the VU level, but **each VU is sequential** on its socket, which matches a single driver but not a fleet-level fixed GPS schedule without custom Go code [Grafana k6 WebSockets docs](https://k6.io/docs/using-k6/protocols/websockets/) (accessed 2026-11-28, confidence: High, tier: Primary). **Artillery** offers open **arrivalRate** for new VUs (hybrid model) but **not constant message RPS**; maintainers steer constant-RPS HTTP tests to tools like **autocannon** [Artillery blog — workload models](https://www.artillery.io/blog/load-testing-workload-models) (accessed 2026-11-28, confidence: High, tier: Established); [Artillery GitHub discussion #2271](https://github.com/artilleryio/artillery/discussions/2271) (accessed 2026-11-28, confidence: Medium, tier: Low). **No sources found** for a maintained **thor** or **websocket-bench** project with wrk2-class CO-safe scheduling suitable for 10K persistent sockets (confidence: Low). **Conclusion:** Hexfare needs a **custom Python multiprocess loader** in `load/`, borrowing wrk2’s schedule math and Scylla’s intended-time latency.

On this M3 Max host, `ulimit -n` is **1 048 575**, `kern.maxfiles` **491 520**, `kern.maxfilesperproc` **245 760**, ephemeral range **49152–65535** (16 384 ports) [local `sysctl`, 2026-11-28]. **10 000 long-lived WebSockets** from `127.0.0.1` to a local shard use **10 000 client ephemeral ports**, which fits in 16 384 **if connections stay up** [Super User — Mr_Pink](https://superuser.com/questions/30352725/why-is-my-hello-world-go-server-getting-crushed-by-apachebench) (accessed 2026-11-28, confidence: High, tier: Established). Churn or extra short-lived HTTP probes can exhaust ports after ~16K connects per 15 s TIME_WAIT [Super User — Spiff](https://superuser.com/questions/145989/does-mac-os-x-throttle-the-rate-of-socket-creation) (accessed 2026-11-28, confidence: High, tier: Established). Mitigations: persistent WS, `SO_REUSEADDR`, optional `lo0` aliases `127.0.0.2+` via `sudo ifconfig lo0 alias … up` to multiply local 4-tuple space [Roger's Blog](http://blog.differentpla.net/blog/2022/10/19/alternate-loopback-addresses/) (accessed 2026-11-28, confidence: Medium, tier: Low); [Super User — Everett](https://superuser.com/questions/458875/how-do-you-get-loopback-addresses-other-than-127-0-0-1-to-work-on-os-x) (accessed 2026-11-28, confidence: High, tier: Low). Default `kern.ipc.somaxconn` **128** is dangerously low for burst accepts; raising it (and matching server listen backlog) requires **`sudo sysctl`** and optionally `/etc/sysctl.conf` persistence [Apple Stack Exchange — felixbuenemann](https://apple.stackexchange.com/questions/406891/reset-tcp-ip-stack-without-rebooting) (accessed 2026-11-28, confidence: Medium, tier: Low). **CPU separation** on one machine is soft: macOS **`taskpolicy`** can set QoS clamps (`-b` background for load gen, default/main for server) but does not expose Linux-style hard CPU affinity [`taskpolicy(8)` on this host]. Practical approach: **separate process counts** (shard servers in `server/`, loaders in `load/`), avoid oversubscribing the same asyncio event loops with 10K accepts on one core, and document that server and generator **contend on the same 12 P-cores + 4 E-cores** (`hw.perflevel0.logicalcpu=12`, `hw.perflevel1.logicalcpu=4`, 2026-11-28).

**Knee of the load curve:** increase **offered rider match rate** in fixed steps while holding **10K drivers × 1 Hz** constant (open-loop). At each step, record p50/p99/p99.9 for **both** latency definitions plus **generator schedule lag**. Stop the sweep when any of: (1) generator invalidation threshold breached (below), (2) p99 more than **doubles** step-over-step for two consecutive steps, (3) error/timeout rate exceeds **0.1%** of rider requests, or (4) server CPU saturates with rising lag. The **knee** is the last step before the first breach—the highest offered load still meeting validity criteria. This mirrors industry practice of stepping offered load until latency growth accelerates, conditioned on honest open-loop measurement [ScyllaDB — benchmarking best practices](https://www.scylladb.com/2021/03/04/best-practices-for-benchmarking-scylla/) (accessed 2026-11-28, confidence: Medium, tier: Established).

> Conflicts noted: PyPI lists **no cp315 wheel** while local **sdist build works**—treat wheels as incomplete for 3.15 until upstream ships them. wrk2’s README cites ~**1 ms** pacing resolution; Hexfare’s **50 ms** p99 target is above that floor but **p99.9** near pacing jitter may still be noisy on macOS.  
> Gaps: No verified primary source found for **Alekssey Shipilev** CO article in this pass (not fetched). **tsung** / **vegeta** WebSocket constant-rate behaviour not read from source. **Exact** `TASK_*` affinity on Apple Silicon for pinning shard vs loader processes not documented in Apple man pages beyond QoS.

---

### Per-source table

| Source | What it does | Idea worth borrowing | Licence (verified) | Where in Hexfare |
|--------|----------------|----------------------|--------------------|------------------|
| [HdrHistogram](https://github.com/HdrHistogram/HdrHistogram) (`de84b0a7…`) | Log-linear HDR histogram; CO correction APIs | 3 significant digits; μs–60 s range; `recordValueWithExpectedInterval` only for closed-loop replay | CC0 / BSD-style (`LICENSE.txt` in clone) | `server/metrics.py` |
| [HdrHistogram_py / PyPI hdrhistogram 0.10.8](https://github.com/HdrHistogram/HdrHistogram_py) (`d4e3f22f…`) | Python + C codec; merge via `add` / V2 encode | Per-process histograms merged in `bench/`; `record_corrected_value` for audits only | Apache 2.0 (`LICENSE` in clone) | `server/metrics.py`, `bench/`, `results/` |
| [wrk2](https://github.com/giltene/wrk2) (`44a94c17…`) | Constant HTTP RPS; CO-safe latency from intended start | `usec_to_next_send` schedule; `expected_latency_start` math; dual corrected/uncorrected reporting | Apache 2.0 (`LICENSE` in clone) | `load/` scheduler, `bench/` validation |
| [Gil Tene — How NOT to Measure Latency (QCon 2015 PDF)](https://qconsf.com/sf2015/system/files/presentation-slides/hownottomeasurelatency_nov2015_qconsf.pdf) | Defines CO; stalled-system thought experiment | README definitions; reject naive `time_after - time_before` under load | Conference slides (Primary) | `docs/DESIGN.md`, `README` |
| [ScyllaDB — On Coordinated Omission (2021)](https://www.scylladb.com/2021/04/22/on-coordinated-omission/) | Intended-time latency; queue vs service | Client latency = `now - intended + service`; invalidate if queueless drops | Vendor engineering blog (Established) | `load/` latency accounting |
| [Marc Brooker — Open and Closed (2023)](https://brooker.co.za/blog/2023/05/10/open-closed/) | Closed vs open tail gap; CO link | Justify open-loop generator; expect closed sim to lie about p99 | Personal blog (Established) | `docs/DESIGN.md` |
| [Schroeder et al., NSDI 2006](https://www.usenix.org/conference/nsdi-06/open-versus-closed-cautionary-tale) | Open vs closed system models | Choose open arrivals for independent drivers/riders | USENIX proceedings (Primary) | `docs/DESIGN.md` |
| [@tyler Treat — Brave New Geek](https://bravenewgeek.com/everything-you-know-about-latency-is-wrong/) | CO popularization | Education / ACKNOWLEDGEMENTS | Blog (Established) | `ACKNOWLEDGEMENTS.md` |
| [Grafana k6 — WebSockets](https://k6.io/docs/using-k6/protocols/websockets/) | WS VU scenario docs | **Anti-pattern reference** (per-VU closed sequence) | Product docs (Primary) | — (custom loader instead) |
| [Artillery — workload models blog](https://www.artillery.io/blog/load-testing-workload-models) | Hybrid open arrivals + closed VUs | **Not sufficient** for fixed GPS RPS; documents CO on wrk/ab | Vendor blog (Established) | — |
| [Roger's Blog — alternate loopback (2022)](http://blog.differentpla.net/blog/2022/10/19/alternate-loopback-addresses/) | `lo0` aliases for more 4-tuples | Scale beyond ~16K ephemeral ports if needed | Blog (Low) | `load/` connection bind addresses |
| Local `sysctl` / `ulimit` (2026-11-28) | macOS limits on this bench machine | Preflight checks in `bench/` | Primary (this host) | `bench/` macOS setup |
| Local Python 3.15 hdrhistogram build (2026-11-28) | cp315 wheel from sdist | Pin sdist + hash; document compiler need | N/A (verification) | `pyproject`/bench docs |

---

### Recommendations

#### Latency definitions (publish verbatim)

**Server service latency:** Elapsed wall time on the shard from the instant a complete **request frame** has been read from the WebSocket (last byte of the framed message available to the application) until the instant the corresponding **offer frame** has been fully enqueued for write to the same connection (or the connection’s outbound serializer accepts the complete offer buffer). Units: microseconds; reported as p50, p99, p99.9 from an HdrHistogram populated only on the server (`server/shard.py`, `server/metrics.py`). This metric is **not** corrected for coordinated omission; it is not a user-perceived response time.

**Client open-loop response latency:** For each timed operation (driver GPS update at 1 Hz and each rider match request at the configured open-loop rate), let `T_intended` be the **scheduled send time** on a global virtual timeline (integer nanoseconds since run epoch), assigned at run start independent of I/O completion. Let `T_done` be the time when the client has received the complete response frame (offer or ack) for that operation. **Client open-loop response latency** = `T_done - T_intended`. Record with `record_value` into a client-side HdrHistogram; **do not** use `record_corrected_value` on the same dataset. If the client actually sends late, still use the original `T_intended` (wrk2 / Scylla intended-operation rule).

#### Histogram choice

Use the **`hdrhistogram`** package (HdrHistogram_py) in-process on server and each loader process: `HdrHistogram(1, 60_000_000, 3)` for microsecond values up to 60 s with three significant digits. Merge loader histograms in `bench/` via `decode_and_add` on V2 encodings after each run. **Do not** implement a separate in-repo HDR unless hdrhistogram fails to build: a minimal log-linear histogram would duplicate codec/merge work and forfeit Java/C interoperability. Pin **hdrhistogram==0.10.8** and record whether the install used wheel or sdist. If build fails on a clean machine, fall back to vendoring a pure-Python port only for bench aggregation—not for the hot recording path without profiling evidence.

#### Load generator design (`load/`)

- Partition **10 000 drivers** across **N loader processes** (start with N = 8–16 on 16 logical CPUs). Each process owns a disjoint driver ID range and maintains **one WebSocket per driver** (persistent).
- Per driver `d`, GPS tick `k`: `T_intended(d,k) = epoch + k × 1_000_000_000` ns (1 Hz open-loop). The event loop wakes at `max(now, T_intended)`; if `now > T_intended` at send, record **schedule lag** = `now - T_intended` and still attribute response latency to `T_intended`.
- Rider match requests: separate open-loop schedule at rate `R` riders/s (Poisson or uniform grid); each request gets `T_intended` at issuance on the global timeline, not when the prior match completes.
- Borrow wrk2’s **catch-up** semantics cautiously: if behind, either send bursts to preserve **count** per interval or mark the run invalid—prefer **invalidate** over shifting the entire timeline (Artillery’s failure mode Scylla calls “queueless drop” / schedule slide).
- Timestamp with `time.perf_counter_ns()`; convert to common epoch at process start.

#### Saturation check (invalidate run)

A run is **invalid** if any of: (1) **schedule lag** p99 &gt; **min(50 ms, 10% of operation period)** for driver ticks or rider requests; (2) more than **0.01%** of intended operations have no send attempt before `T_intended + 2× period`; (3) uncorrected vs intended-time histograms diverge materially (wrk2 `-U` style spot-check on a sample process). Store `generator_valid: false` in results JSON and **do not** quote p99 against the headline SLO.

#### Knee procedure (`bench/`)

1. Warmup 60 s at target load (discarded).
2. Hold drivers at **10K × 1 Hz**; step rider rate `R` through a predetermined ladder (e.g. 50, 100, 200, … matches/s until invalid).
3. Each step: run ≥120 s after warmup; collect both latencies, lag, CPU%, drops.
4. **Knee** = max `R` where `generator_valid` is true and p99 server and client latencies are both below the published SLO (50 ms for the hypothesis test).
5. Plot load curve: x = offered rider rate, y = p50/p99/p99.9 (two series per metric).

#### macOS setup steps

1. Preflight: `ulimit -n` ≥ 65536 (raise in shell profile if needed—no sudo); confirm `kern.maxfiles` ≥ 2× total fds (server + 10K clients + overhead).
2. Optional port headroom: `sudo sysctl -w net.inet.ip.portrange.first=32768` (and `hifirst`) to widen ephemeral range [Apple Stack Exchange — felixbuenemann](https://apple.stackexchange.com/questions/406891/reset-tcp-ip-stack-without-rebooting) (accessed 2026-11-28, confidence: Medium).
3. Listen backlog: `sudo sysctl -w kern.ipc.somaxconn=4096`; match shard `listen` backlog.
4. Many aliases (only if &gt;16K short-lived connects): `sudo ifconfig lo0 alias 127.0.0.N up`.
5. Run shard servers with default/main QoS; wrap loader with `taskpolicy -b` to reduce priority inversion (optional, document in JSON).
6. Document all sysctl changes in results JSON; **sudo required** for sysctl and `ifconfig` aliases only—**not** for `ulimit` on this host.

#### Results JSON schema (`results/`)

```json
{
  "schema_version": 1,
  "run_id": "uuid",
  "valid": true,
  "generator_valid": true,
  "git_commit": "sha",
  "python_version": "3.15.2",
  "python_free_threaded": false,
  "python_flags": [],
  "os": { "name": "darwin", "version": "...", "arch": "arm64" },
  "hardware": {
    "model": "MacBook Pro",
    "chip": "Apple M3 Max",
    "logical_cpus": 16,
    "perf_cores": 12,
    "efficiency_cores": 4,
    "memory_gb": 64
  },
  "benchmark": {
    "drivers": 10000,
    "driver_rate_hz": 1,
    "rider_offer_rate_per_s": 500,
    "warmup_s": 60,
    "measure_s": 120,
    "loader_processes": 12,
    "shard_processes": 4,
    "loopback_aliases": ["127.0.0.1"]
  },
  "sysctl": {
    "kern.maxfiles": 491520,
    "kern.ipc.somaxconn": 4096,
    "net.inet.ip.portrange.first": 49152,
    "net.inet.ip.portrange.last": 65535
  },
  "ulimit_nofile": 1048575,
  "latency_definitions": {
    "server_service_us": "request frame read → offer frame write",
    "client_open_loop_us": "T_done - T_intended"
  },
  "percentiles_us": {
    "server_service": { "p50": 0, "p99": 0, "p99_9": 0 },
    "client_open_loop": { "p50": 0, "p99": 0, "p99_9": 0 }
  },
  "schedule_lag_us": { "p50": 0, "p99": 0, "p99_9": 0, "max": 0 },
  "histograms": {
    "server_service_hdr_v2_b64": "...",
    "client_open_loop_hdr_v2_b64": "..."
  },
  "load_curve_knee_rider_rate_per_s": null,
  "notes": ""
}
```

---

### Risks

1. **Co-located load + server on one laptop** confounds CPU cache, loopback stack, and Python GIL/asyncio scheduling; open-loop lag may invalidate runs before the server actually fails, or the opposite—valid generator but unrealistic single-host tail.
2. **hdrhistogram on Python 3.15** lacks official PyPI cp315 wheels and tox coverage; reproducibility depends on sdist + C compiler until upstream releases cp315.
3. **macOS pacing granularity** (~1 ms in wrk2’s experience) and asyncio timer resolution may dominate variance for service times under 10 ms, making sub-50 ms p99 less informative than p99.9 or server-only histograms.
4. **10K persistent sockets** stress fd tables and shard accept loops; `somaxconn=128` default can cause silent connection delay not reflected in server-only timestamps if accept is slow.
5. Publishing **server service latency** that meets 50 ms while **client open-loop** does not—or vice versa—creates misleading README numbers unless both are always reported.

---

### Conflicts and Gaps

- **Wheel vs build:** PyPI shows cp310–cp314 wheels only; this researcher **built cp315 locally**—contradicts “no 3.15 support” in README/tox while demonstrating practical viability.
- **CO correction vs intended time:** HdrHistogram and wrk2 use **different** remedies; Hexfare must use **intended-time recording** for client metrics and avoid mixing with `record_corrected_value` on the same histogram [HdrHistogram `AbstractHistogram.java`](https://github.com/HdrHistogram/HdrHistogram/blob/de84b0a7de2378abfc405da503bf4898e84ea98e/src/main/java/org/HdrHistogram/AbstractHistogram.java) (lines 489–492).
- **Gaps:** No primary read of **vegeta**, **tsung**, **autocannon** WebSocket paths; no **Shipilev** primary post; no Apple-documented **hard CPU pinning** for M3 Max beyond `taskpolicy` QoS; **thor** / **websocket-bench** tools not located.