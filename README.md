# Hexfare

**Build a city. Break the dispatch. Replay what happened.**

Hexfare is a ride-dispatch research lab. The same dispatch core powers a deterministic
simulator and a local, durable cluster, so you can inspect a match, introduce a failure,
and follow the evidence back to the decision that caused it.

[Get started](#get-started) · [How it works](#how-it-works) · [Experiments & evidence](#experiments--evidence) · [Design](docs/DESIGN.md)

## Get started

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --extra serve --extra matching
uv run hexfare demo
```

Open **http://127.0.0.1:8788** to watch the synthetic city. No API key or dataset is needed.

Record a city and replay its decisions:

```sh
uv run hexfare sim --seed 42 --out artifacts/city.json
uv run hexfare replay artifacts/city.json
uv run hexfare view artifacts/city.json
```

## How it works

```mermaid
flowchart LR
    City["Simulator<br/>virtual time + faults"] --> Core["Dispatch core<br/>match · hold · commit"]
    Clients["Drivers + riders"] --> Gateway["Local gateway"]
    Gateway --> Shards["Shard workers<br/>dispatch core per shard"]
    Shards --> Ledger[("SQLite WAL<br/>ingress + effects")]
    City --> Evidence["Trace + state digests"]
    Ledger --> Recovery["Replay + fenced recovery"]
    Evidence --> Replay["Verify + minimize"]
```

The simulator drives the core with virtual time. In the cluster, driver IDs choose stable
shards; a gateway coordinates searches, while each driver’s shard owns its holds and
assignments. Durable ingress and effects let a restarted worker recover its state. See
[design](docs/DESIGN.md) and the [cluster audit](docs/plans/phase-3-completion-audit.md)
for the full safety boundary.

## Try a failure

```sh
uv run hexfare bugs
uv run hexfare cluster-replay results/phase3/faults.json
```

The first command runs two planted-bug demonstrations and saves failure bundles. The
second re-executes the checked-in 100-seed durable fault campaign. Replay and reduce a
captured bundle with `hexfare replay <bundle>` and `hexfare minimize <bundle> --out <dir>`.

To run the local cluster:

```sh
uv run hexfare cluster-serve --ledger-path artifacts/cluster.sqlite3 --shards s0 s1
```

## Experiments & evidence

- **Matching and movement:** compare greedy and batch policies, synthetic demand, historical
  trip inputs, and frozen road networks. [Research guide](docs/RESEARCH.md) · [Road routing](docs/ROUTING.md)
- **Capacity:** the single-authority 10K-driver experiment bracketed its pooled short-window
  service target at **5–25 requests/s**. Individual runs varied; this is not a sustained SLA.
  [Measurements and raw results](docs/plans/phase-2-measurements.md)
- **Recovery:** 100 seeded fault schedules replayed; real process tests cover worker kills,
  handoff and delayed delivery. [Campaign evidence](results/phase3/README.md)

Hexfare is an alpha research project. The cluster runs on one machine with shared SQLite;
replicated storage, machine-loss recovery and public authentication are future work. Exact
replay requires compatible code and dependencies. [Protocol](docs/PROTOCOL.md) ·
[Implementation](docs/IMPLEMENTATION.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
