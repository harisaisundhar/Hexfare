# Hexfare

**Dispatch happens. Replay it.**

A ride-dispatch lab where bad timing leaves good evidence. Run a city, inject a fault,
and trace a ride from offer to commitment. One dispatch core powers both a deterministic
simulator and a durable local cluster.

![Animated visualization of a seeded city and verified expired-hold failure replay](docs/assets/demo.gif)

<sub>Recorded simulation frames and a verified failure replay, condensed for this demo.</sub>

Python 3.13+ · Research alpha · [MIT](LICENSE)

[Quick start](#quick-start) · [Architecture](#architecture) · [Pick a route](#pick-a-route) · [The receipts](#the-receipts) · [Contribute](CONTRIBUTING.md)

## Quick start

With [uv](https://docs.astral.sh/uv/) installed:

```sh
git clone https://github.com/harisaisundhar/Hexfare.git
cd Hexfare
uv sync --extra serve --extra matching
uv run hexfare demo
```

Open **http://127.0.0.1:8788**. Explore a synthetic city, inspect a driver, and follow
a ride from offer to commitment. Your first fare is synthetic; the decisions are real.
No API keys or datasets required.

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

## Pick a route

Expand a route and take Hexfare for a spin.

<details>
<summary><strong>🧭 Follow a ride from seed to replay</strong></summary>

Record a city, verify its execution, then pause, step and seek through it:

```sh
uv run hexfare sim --seed 42 --out artifacts/city.json
uv run hexfare replay artifacts/city.json
uv run hexfare view artifacts/city.json
```

Same recorded inputs. Same decisions. A trace you can inspect.

</details>

<details>
<summary><strong>🐛 Give dispatch a deliberately bad day</strong></summary>

```sh
uv run hexfare bugs
```

Two planted-bug demonstrations, each paired with a healthy control. The command saves
failure bundles you can replay with `hexfare replay <bundle>` and shrink with
`hexfare minimize <bundle> --out <dir>`. A smaller scenario, with the same failure.

</details>

<details>
<summary><strong>🧱 Meet the shards. Keep the commitments.</strong></summary>

Replay the 100-seed virtual fault campaign:

```sh
uv run hexfare cluster-replay results/phase3/faults.json
```

Or start two durable workers behind a local gateway:

```sh
uv run hexfare cluster-serve --ledger-path artifacts/cluster.sqlite3 --shards s0 s1
```

Accepted rides survive worker restart. The [recovery audit](docs/plans/phase-3-completion-audit.md)
shows the real process-kill tests and the limits of that promise.

</details>

## The receipts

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

Bug reports welcome. Replays especially. See the [roadmap issue](https://github.com/harisaisundhar/Hexfare/issues/1), start with [contributing](CONTRIBUTING.md),
explore the [dispatch core](src/hexfare/core/dispatch.py), or bring a reproducible failure.
