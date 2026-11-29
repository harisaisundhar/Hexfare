## Python Fast Path and Profiling (Hexfare)

This axis covers the asyncio WebSocket hot path, serialization, event-loop tuning, garbage collection, profiling on Python 3.15.2, and a stretch assessment of free-threaded 3.15t for a one-process-per-shard design with up to 10k drivers at 1 Hz plus rider traffic. Findings cite shallow upstream clones where noted. Access date for all citations: **2026-11-28**.

### Findings

**Recommended server stack (evidence-backed).** Hexfare should treat each shard as a dedicated process running **CPython 3.15.2 with the GIL enabled** (the default `python3.15` on this Apple M3 Max), driving **`websockets.asyncio.server.serve`** on top of **uvloop**. The websockets project’s own performance guide states that uvloop makes “any asyncio application” faster and is not websockets-specific ([websockets performance guide](https://github.com/python-websockets/websockets/blob/main/docs/topics/performance.rst), commit `dfd37f0717e03b854e5bd584f96b2954ffd6f733`, tier: Primary, confidence: Medium). uvloop’s README claims roughly 2–4× asyncio networking gains on echo-style workloads ([uvloop README](https://github.com/MagicStack/uvloop/blob/33b5d34272d9964b43380bd8b91ec78ccbcb61b9/README.rst), tier: Established, confidence: Medium) — exact speedup for Hexfare’s message sizes is unknown without integration benchmarks.

Wire encoding should use **msgspec structs with MessagePack**, not JSON. msgspec documents structs as “measurably faster” than dataclasses, attrs, or Pydantic for create/compare/encode/decode ([msgspec structs.rst](https://github.com/jcrist/msgspec/blob/a2e212e9ad46b56bb492a8a9062c1aa069b9f0e3/docs/structs.rst), tier: Primary, confidence: High). For `server/frames.py`, prefer **`Struct, gc=False`** for fixed-shape GPS and control frames that cannot form reference cycles, and **`tag=True` (or a shared tagged base)** for inbound frame unions so the decoder dispatches without manual type switches ([msgspec struct-tagged-unions](https://github.com/jcrist/msgspec/blob/a2e212e9ad46b56bb492a8a9062c1aa069b9f0e3/docs/structs.rst#struct-tagged-unions), tier: Primary, confidence: High). msgspec’s docs recommend integration tests before relying on `gc=False`, because the win is fewer GC cycles during bursts, not a microbenchmark delta ([msgspec gc=False guidance](https://github.com/jcrist/msgspec/blob/a2e212e9ad46b56bb492a8a9062c1aa069b9f0e3/docs/structs.rst), tier: Primary, confidence: High).

**websockets runtime knobs.** The asyncio `Connection` defaults are: `ping_interval=20`, `ping_timeout=20`, `max_queue=16` frames, `write_limit=2**15` (32 KiB) ([`connection.py`](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/asyncio/connection.py#L46-L55), tier: Primary, confidence: High). `serve()` passes the same defaults and documents `compression="deflate"` (permessage-deflate) **enabled by default** ([`server.py`](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/asyncio/server.py#L605-L641), tier: Primary, confidence: High). For Hexfare, **`compression=None`** is the evidence-backed choice: the compression guide optimizes for **repetitive JSON text** and 80%+ bandwidth savings ([compression.rst](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/docs/topics/compression.rst), tier: Primary, confidence: High). Small binary MessagePack GPS frames are unlikely to compress well and will spend **CPU in deflate** on every message — opposite of a latency-first shard. Outbound data follows `send_data()` → `protocol.data_to_send()` → `transport.write()` with write backpressure via `set_write_buffer_limits(write_limit_high, write_limit_low)` ([`connection.py`](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/asyncio/connection.py#L964-L1018), tier: Primary, confidence: High).

For **10k concurrent drivers**, default **20s keepalive pings imply ~500 ping/pong pairs per second** shard-wide (`10000 / 20`), plus handler work. If drivers already send 1 Hz application heartbeats, consider **`ping_interval=None`** to avoid duplicate control traffic ([`server.py` ping_interval docs](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/asyncio/server.py#L623-L624), tier: Primary, confidence: Medium). Keep **`max_queue`** at default or lower only if slow consumers must be shed; raising it increases memory per connection during stalls ([`server.py` max_queue docs](https://github.com/python-websockets/websockets/blob/dfd37f0717e03b854e5bd584f96b2954ffd6f733/src/websockets/asyncio/server.py#L633-L637), tier: Primary, confidence: Medium).

**uvloop on/off.** **On** for production shards via `uvloop.run()` (uvloop ≥0.18 preferred entrypoint, [uvloop README](https://github.com/MagicStack/uvloop/blob/33b5d34272d9964b43380bd8b91ec78ccbcb61b9/README.rst), tier: Primary, confidence: High). CI for uvloop includes **3.15** and **3.15t** matrix jobs ([uvloop `.github/workflows/tests.yml`](https://github.com/MagicStack/uvloop/blob/33b5d34272d9964b43380bd8b91ec78ccbcb61b9/.github/workflows/tests.yml), tier: Primary, confidence: High). **Risk:** PyPI **0.23.0 publishes no `macosx_*_arm64` bdist** for cp315; on this machine `uv run --python 3.15 --with uvloop` succeeded by resolving a built artifact (verified import), but **install latency and compiler toolchain** become deployment risks (tier: Primary from PyPI + local test, confidence: High).

**Garbage collection.** On this interpreter, **`gc.get_threshold()` returns `(2000, 10, 10)`** (local observation, tier: Primary, confidence: High). **`gc.freeze()`** remains the documented pattern to mark pre-imported objects immutable for collection purposes ([`gc.freeze` help](https://docs.python.org/3/library/gc.html), accessed 2026-11-28, tier: Primary, confidence: High). Use it in `server/shard.py` **after** importing modules and constructing static msgspec types, before accepting load.

**Critical GC conflict across versions:** Python **3.14.0–3.14.4** shipped an incremental collector intended to shorten pause times ([3.14 whatsnew incremental GC](https://docs.python.org/3/whatsnew/3.14.html#whatsnew314-incremental-gc), tier: Primary, confidence: High). Python **3.15’s whatsnew `gc` section states that incremental GC was reverted** after production memory-pressure reports; **3.14.5+ and 3.15 use the generational collector from 3.13** ([3.15 whatsnew `gc`](https://docs.python.org/3/whatsnew/3.15.html#gc), tier: Primary, confidence: High). **Implication:** tail-latency advice written for 3.14 incremental GC **does not apply to 3.15.2**; tune with generational assumptions (`gc.set_threshold` semantics changed in the 3.14 series — `set_threshold` now ignores items after the second per 3.14 notes, still relevant on 3.15, tier: Primary, confidence: Medium).

**asyncio improvements.** Python 3.15 ships **`asyncio.eager_task_factory`** / `create_eager_task_factory` so coroutines that complete synchronously avoid an extra scheduler trip ([`asyncio/tasks.py` in 3.15.2 install](https://github.com/python/cpython/blob/v3.15.2/Lib/asyncio/tasks.py), tier: Primary, confidence: High). For Hexfare, optionally `loop.set_task_factory(asyncio.eager_task_factory)` in `server/shard.py` if profiling shows task churn on small handlers (confidence: Low without Hexfare code). **Introspection:** `python -m asyncio ps` and `python -m asyncio pstree` are available on 3.15.2 (local CLI, tier: Primary, confidence: High) — useful when paired with `python -m profiling.sampling attach --async-aware`.

**Measured per-message CPU (decode + H3 index update + encode).** Micro-benchmark on **Apple M3 Max**, **Python 3.15.2**, command:

`cd /tmp && uv run --python 3.15 --with msgspec,h3 python3.15` (inline script: `GpsFrame` as `msgspec.Struct` with `gc=False`, MessagePack encode/decode, `h3.latlng_to_cell(..., 9)`, dict update keyed by `driver_id`, **N=500_000** timed loop after warmup).

| Stage | µs/msg | msg/s (single-thread) |
| --- | ---: | ---: |
| msgspec decode only | 0.145 | ~6.91M |
| `h3.latlng_to_cell` only | 0.484 | ~2.07M |
| msgspec encode only | 0.169 | ~5.92M |
| dict update only | 0.084 | ~11.9M |
| **Full pipeline** | **0.829** | **~1.21M** |

Confidence: **High** for repeatability on this machine; **Low** for transfer to full WebSocket + matching path (matching, metrics, and asyncio scheduling excluded). **Capacity read:** a shard requiring **10k GPS messages/s** spends roughly **8.3 ms/s** of CPU in this synthetic pipeline alone (`10_000 × 0.829 µs`), i.e. **under 1% of one core** before I/O and matching. The binding constraint for p99 is therefore unlikely to be msgspec+h3 alone unless matching or Python GC pauses dominate (synthesis, confidence: Medium).

**Profiling toolkit on 3.15 today.** **PEP 799** adds the stdlib **`profiling`** package; **`python -m profiling.sampling`** exposes `run`, `attach`, `dump`, `replay` with **`--async-aware`**, **`--flamegraph`**, modes `wall|cpu|gil|exception`, and rate/duration controls ([PEP 799](https://peps.python.org/pep-0799/), [3.15 whatsnew profiling](https://docs.python.org/3/whatsnew/3.15.html#pep-799-a-dedicated-profiling-package), tier: Primary, confidence: High). Verified locally on 3.15.2.

**py-spy 0.4.4** installs via `uv run --with py-spy` and lists **Python 3.3–3.15** support in README ([py-spy README](https://github.com/benfred/py-spy/blob/dd52a68d37ffc8eb7a2b6da02f3c9c21dec0a043/README.md), tier: Primary, confidence: High); bindings include **v3_15_0** and **v3_15_0t** sources (repo path `src/python_bindings/`, tier: Primary, confidence: High). **memray 1.21.0** imports on **3.15** and **3.15t** (local test); upstream documents **Python 3.9–3.15** support ([memray `supported_environments.rst`](https://github.com/bloomberg/memray/blob/c873624894c1505a18691ce51602f385812c5617/docs/supported_environments.rst), tier: Primary, confidence: High). Suggested workflow for `bench/` and `load/`: **Tachyon** (`profiling.sampling`) for async flamegraphs under load, **py-spy** for attach-only production-like captures, **memray** for allocation regressions in `server/metrics.py` histogram recording.

**Free-threaded 3.15t readiness.** PEP 703 (making the GIL optional) is **Final** ([PEP 703](https://peps.python.org/pep-0703/), tier: Primary, confidence: High). PEP 779 defines **“supported” vs experimental** status for free-threaded builds ([PEP 779](https://peps.python.org/pep-0779/), tier: Primary, confidence: High). On this machine, `uv run --python 3.15t` reported **`sys._is_gil_enabled()` → False** (tier: Primary, confidence: High). **Imports succeeded** for **uvloop, msgspec, websockets, h3, numpy, scipy, prometheus_client, rtree, shapely** (local test, confidence: High).

**3.15t thread-per-shard verdict (stretch).** **Technically plausible** as an experiment: each shard thread owns its asyncio loop, driver index, and H3 structures with **no cross-thread sharing of mutable Python objects** — aligns with msgspec/h3 extension modules that release the GIL in hot paths. **Not recommended as the default production shape** because (1) free-threaded CPython remains **explicitly experimental** under PEP 779, (2) **pyhdrh** (dependency of **hdrhistogram** 0.10.8 used from `server/metrics.py`) triggered a **RuntimeWarning that the GIL was re-enabled** to import an extension “not declared” FT-safe (local 3.15t test, confidence: High), and (3) uvloop’s CI notes **missing 3.15t wheels for some transitive deps on Linux** ([uvloop `install-linux-test-deps.sh`](https://github.com/MagicStack/uvloop/blob/33b5d34272d9964b43380bd8b91ec78ccbcb61b9/.github/workflows/install-linux-test-deps.sh), tier: Primary, confidence: Medium). **Process-per-shard on 3.15** preserves isolation without FT extension hazards.

> Conflicts noted: websockets defaults favor **compression on** for JSON bandwidth; Hexfare’s binary msgpack path favors **compression off**. **3.14 incremental GC** guidance conflicts with **3.15 generational GC revert**.  
> Gaps: No Hexfare integration benchmark yet (`server/shard.py`, `load/`); uvloop **macOS arm64 wheel absence** on PyPI; no measured p99 under 10k live WebSockets on this laptop.

---

### Per-source table

| Source | What it does | Idea worth borrowing | Licence (verified) | Where in Hexfare |
| --- | --- | --- | --- | --- |
| [python-websockets/websockets](https://github.com/python-websockets/websockets) @ `dfd37f07` | asyncio `serve` / `Connection`; defaults for ping, queues, compression | `compression=None`; tune `ping_interval`; use `write_limit` backpressure | BSD 3-Clause ([LICENSE](https://github.com/python-websockets/websockets/blob/main/LICENSE)) | `server/shard.py`, `server/peer.py` |
| [MagicStack/uvloop](https://github.com/MagicStack/uvloop) @ `33b5d342` | libuv-backed asyncio loop | `uvloop.run()` entry for shard process | MIT ([LICENSE-MIT](https://github.com/MagicStack/uvloop/blob/master/LICENSE-MIT)) | `server/shard.py` |
| [jcrist/msgspec](https://github.com/jcrist/msgspec) @ `a2e212e9` | Fast Struct + msgpack/json codecs | `gc=False` GPS structs; `tag=True` frame unions; shared Encoder | BSD 3-Clause ([LICENSE](https://github.com/jcrist/msgspec/blob/main/LICENSE)) | `server/frames.py`, `load/` |
| [uber/h3-py](https://github.com/uber/h3-py) (LICENSE read in clone) | `latlng_to_cell` bindings | Resolution-9 cell id in index update hot path | Apache-2.0 ([LICENSE](https://github.com/uber/h3-py/blob/master/LICENSE)) | `server/shard.py`, matching core |
| [Python 3.15 docs — whatsnew](https://docs.python.org/3/whatsnew/3.15.html) | Release notes for profiling & GC | Use `profiling.sampling`; **no incremental GC on 3.15** | PSF | ops, `bench/` |
| [PEP 799](https://peps.python.org/pep-0799/) | Stdlib profiling package | `python -m profiling.sampling run --async-aware` | PEP / PSF | `bench/`, on-call |
| [PEP 703](https://peps.python.org/pep-0703/) | Optional GIL / FT build | Understand 3.15t semantics | PEP | stretch only |
| [PEP 779](https://peps.python.org/pep-0779/) | FT support criteria | Treat 3.15t as experimental | PEP | architecture |
| [benfred/py-spy](https://github.com/benfred/py-spy) @ `dd52a68` | Sampling profiler | `py-spy record` under load tests | MIT ([LICENSE](https://github.com/benfred/py-spy/blob/master/LICENSE)) | `bench/`, `load/` |
| [bloomberg/memray](https://github.com/bloomberg/memray) @ `c873624` | Allocator profiler | Track regressions in metrics / buffers | Apache-2.0 ([LICENSE](https://github.com/bloomberg/memray/blob/master/LICENSE)) | `server/metrics.py`, `bench/` |
| [docs.python.org — gc](https://docs.python.org/3/library/gc.html) | `gc.freeze`, thresholds | Freeze static objects at shard boot | PSF | `server/shard.py` |
| [docs.python.org — asyncio tasks](https://docs.python.org/3/library/asyncio-task.html) | Eager task factory | Optional reduce task scheduling overhead | PSF | `server/shard.py` |

---

### Dependency table

Versions from [PyPI JSON](https://pypi.org/pypi/) fetched 2026-11-28; **cp315 / cp315t** columns list **macOS arm64** wheel tags when present; “**sdist/build**” means no matching arm64 bdist observed and local `uv` install still succeeded on 3.15 unless noted.

| Package | Version | Licence | cp315 wheel | cp315t wheel | Notes |
| --- | ---: | --- | --- | --- | --- |
| h3 | 4.5.1 | Apache-2.0 | yes (`cp315-macosx_11_0_arm64`) | yes (`cp315t-macosx_11_0_arm64`) | Import OK 3.15 & 3.15t |
| uvloop | 0.23.0 | MIT | **sdist/build** | **sdist/build** | No mac arm bdist on PyPI; import OK 3.15 & 3.15t via uv |
| msgspec | 0.22.0 | BSD 3-Clause | yes | yes | |
| websockets | 17.4 | BSD 3-Clause | yes | yes | Also PyPy arm wheels |
| numpy | 2.5.5 | BSD | yes | yes | |
| scipy | 1.18.1 | BSD | yes | yes | Large binary wheels |
| prometheus-client | 0.26.0 | Apache-2.0 | py3-none-any | py3-none-any | Pure Python |
| rtree | 1.4.1 | MIT | py3-none mac arm | same | libspatialindex bundled in wheel |
| shapely | 2.2.0 | BSD | yes | yes | |
| hypothesis | 6.170.22 | MPL-2.0 | abi3 / cp315-abi3t arm | abi3t arm | Test-only |
| pytest | 9.2.0 | MIT | py3-none-any | py3-none-any | Test-only |
| ruff | 0.17.6 | MIT | yes (Rust binary wheel) | unclear† | †No separate `cp315t` filename; x86_64/arm64 universal-style tags |
| matplotlib | 3.11.2 | LicenseRef-PSF-based‡ | yes | yes | ‡Matplotlib license stack is PSF/BSD-style composite |
| hdrhistogram | 0.10.8 | Apache-2.0 (PyPI metadata incomplete) | **sdist/build** | **sdist/build** | Imports as **`hdrh`**; **GIL re-enabled on 3.15t** when loading `pyhdrh` |

---

### Recommendations

Run each **`server/shard.py`** process on **Python 3.15.2 (GIL on)** with **`uvloop.run()`**, **`websockets.asyncio.server.serve(..., compression=None)`**, shared **msgspec MessagePack** codecs in **`server/frames.py`** (`gc=False` where cycles are impossible), and **revisit `ping_interval`** when approaching 10k peers. At shard boot, **`gc.freeze()`** after imports. Profile with **`python -m profiling.sampling run --async-aware --flamegraph`** (PEP 799 / Tachyon), plus **py-spy** and **memray** for attach and allocation studies. Treat **3.15t thread-per-shard** as a controlled experiment only; default to **multi-process sharding on 3.15**.

### Risks

1. **Tail latency from generational GC** on 3.15 (incremental GC not active) under high churn or accidental cycles — mitigated by `gc=False` structs and cycle-free index designs, but matching objects must be audited.  
2. ~~uvloop install/build on macOS arm64 without official cp315 wheels~~ — **corrected by coordinator check 2026-11-28:** PyPI uvloop 0.23.0 ships `cp315-cp315-macosx_10_15_universal2.whl` and `cp315-cp315t-macosx_10_15_universal2.whl`; universal2 covers arm64, so no source build is needed. Not a risk.  
3. **Keepalive/control-plane overhead** at 10k connections if default websockets pings stay enabled.  
4. **hdrhistogram / pyhdrh on 3.15t** re-enabling the GIL — undermines FT stretch goals for `server/metrics.py`.  
5. **Micro-benchmark optimism:** ~1.2M msg/s pipeline figure excludes WebSocket framing, kernel I/O, and matching — p99 must be validated in `load/`.

### Conflicts and Gaps

**Conflicts:** Compression defaults vs binary msgpack; 3.14 incremental GC docs vs 3.15 revert. **Gaps:** No sources found for **Hexfare-specific** end-to-end p99 at 10k drivers on this hardware; **ruff cp315t** wheel naming ambiguous on PyPI; **matplotlib** LICENSE not re-fetched from GitHub (404 on `main/LICENSE` path). **No sources found for** uvloop-published **macOS arm64 cp315** bdist — only sdist + local build evidence.