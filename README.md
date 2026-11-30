# Hexfare

**Dispatch rides. Inject faults. Replay the decisions.**

A ride-dispatch research lab with one core and two ways to run it: a deterministic
simulator and a durable local cluster. Watch drivers move, compare matching policies,
and reproduce the failures behind a decision.

Python 3.13+ · Research alpha · [MIT](LICENSE)

[Quick start](#quick-start) · [Architecture](#architecture) · [Break & replay](#break--replay) · [Evidence](#evidence) · [Contribute](CONTRIBUTING.md)

## Quick start

With [uv](https://docs.astral.sh/uv/) installed:

```sh
git clone https://github.com/harisaisundhar/Hexfare.git
cd Hexfare
uv sync --extra serve --extra matching
uv run hexfare demo
```

Open **http://127.0.0.1:8788**. Explore a synthetic city, inspect a driver, and follow
a ride from offer to commitment. No API keys or datasets required.

## Architecture

**One dispatch core. Two runtimes.**

```mermaid
flowchart TB
    subgraph simulation["SIMULATE · REPLAY"]
        direction LR
        World["Virtual city<br/>seeded events + faults"] --> SimCore["Dispatch core<br/>match → hold → commit"]
        SimCore --> Trace["Trace + state digests<br/>verify · reduce · inspect"]
    end
    subgraph serving["SERVE · RECOVER"]
        direction LR
        Clients["Drivers + riders"] <--> Gateway["Local gateway<br/>search + retry"]
        Gateway <--> Workers["Shard workers<br/>dispatch core per shard"]
        Workers <-->|"journal / replay"| WAL[("SQLite WAL<br/>ingress + effects")]
    end
    simulation ~~~ serving
    classDef core fill:#0f766e,stroke:#0f766e,color:#fff
    class SimCore,Workers core
```

Both runtimes use the same dispatch implementation. Driver IDs select stable shards;
each driver's shard owns its holds and assignments. The gateway coordinates searches
and retries. Workers journal decisions before delivery and recover under fenced epochs.
[Design](docs/DESIGN.md) · [Wire protocol](docs/PROTOCOL.md) · [Recovery guarantees](docs/plans/phase-3-completion-audit.md)

## Break & replay

Record a city, verify its execution, then explore it:

```sh
uv run hexfare sim --seed 42 --out artifacts/city.json
uv run hexfare replay artifacts/city.json
uv run hexfare view artifacts/city.json
```

Try `uv run hexfare bugs` for two planted-bug demonstrations. Each saves a failure
bundle you can replay and reduce with `hexfare minimize <bundle> --out <dir>`.

Replay the recorded fault campaign, or start the durable cluster:

```sh
uv run hexfare cluster-replay results/phase3/faults.json
uv run hexfare cluster-serve --ledger-path artifacts/cluster.sqlite3 --shards s0 s1
```

## Evidence

- **Compare policies.** Greedy and batch matching, historical trip inputs, movement
  and frozen road networks. [Research](docs/RESEARCH.md) · [Road models](docs/ROUTING.md)
- **Inspect the measurements.** A 10K-driver single-authority experiment bracketed its
  pooled short-window service target at **5–25 requests/s**. Runs varied; these results
  establish no sustained SLA. [Measurement ledger](docs/plans/phase-2-measurements.md)
- **Replay the faults.** 100 seeded schedules plus real process tests for kills,
  handoff and delayed delivery. [Raw evidence & reproduction](results/phase3/README.md)

The cluster runs on **one machine with shared SQLite**. Replicated storage, machine-loss
recovery and public authentication are future work. Exact replay requires compatible
code and dependencies.

Want to help? Start with [contributing](CONTRIBUTING.md), explore the
[dispatch core](src/hexfare/core/dispatch.py), or bring a reproducible failure.
