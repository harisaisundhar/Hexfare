# Hexfare

**Dispatch happens. Replay it.**

A local ride-dispatch lab for engineers. Run a city, follow a request, give it a bad day,
and keep the evidence. One dispatch core powers recorded simulations and live local clusters.

![Engine visualization: a seeded city in motion followed by a verified expired-offer failure replay](docs/assets/demo.gif)

<sub>Recorded simulation data and verified replay output, condensed into an engine visualization.
Use the quick start below to open the current browser workspace.</sub>

Python 3.13+ · Research alpha · [MIT](LICENSE)

[Quick start](#quick-start) · [Take it for a spin](#take-it-for-a-spin) · [Under the hood](#under-the-hood) · [Contribute](CONTRIBUTING.md)

## Quick start

Install [uv](https://docs.astral.sh/uv/), then:

```sh
git clone https://github.com/harisaisundhar/Hexfare.git
cd Hexfare
uv sync --extra serve --extra matching
uv run hexfare lab
```

Open **[localhost:8788](http://127.0.0.1:8788/)**. Your run library is the starting line.
The built-in presets need no API keys, datasets, or network access after installation.
No Node or frontend build required.

## Take it for a spin

1. **Run a small city.** Choose **New scenario → Baseline city → Run & inspect**.
   Start with 20 drivers, 30 potential requests, and seed 42. Arrivals stop after
   10 simulated seconds; outstanding trips continue until they finish.
2. **Follow one request.** Select it to see its recorded events, offers, and assignments.
   Inspect the state before and after an event. The expandable map provides sampled
   spatial context; the timeline follows the exact recorded events.
3. **Break one rule.** Try **Expired offer acceptance** or **Replaced driver session**.
   Each planted bug comes with a healthy control. Find the failed invariant, verify
   the replay, and reduce supported failures to a smaller reproducer.
4. **Keep the receipts.** Duplicate and edit a scenario, compare outcomes, or export
   its evidence ZIP. Import it into another workspace to inspect and verify it.

Want to watch a commitment survive a restart? Choose **Start live session → Local cluster**.
Inspect the shards, restart a worker, and follow its recovery. **Freeze view** pauses your
observation; the city keeps running.

## What you can explore

| Question | Where to go |
|---|---|
| Why did this request succeed or fail? | Request list → event timeline → linked entities |
| Does another matching policy change the outcome? | **Studies** for paired experiments; **Compare** for individual runs |
| Can I pick up an interrupted experiment? | **Job history** → resume a compatible study |
| What happens when a worker restarts? | **Live sessions** → durable authority or local cluster |
| Can I use trip data or road networks? | **New scenario → Historical data and frozen roads** |

Runs, jobs, and prepared inputs live in ignored `artifacts/lab/` by default. Completed
evidence stays immutable. To use another workspace, change the port, or open existing evidence:

```sh
uv run hexfare lab --workspace artifacts/my-lab --port 8789
uv run hexfare lab --open artifacts/my-run
```

One app owns each workspace at a time. Stop it with **Ctrl-C**; saved evidence remains available.

## Prefer a terminal?

Record a city, verify it, then open the same browser workspace:

```sh
uv run hexfare sim --seed 42 --bundle --out artifacts/city-run
uv run hexfare replay artifacts/city-run
uv run hexfare view artifacts/city-run
```

Use a fresh output directory for each bundle. `uv run hexfare bugs` records both planted
failure demonstrations. Existing simulation, research, serving, and cluster commands remain
available; `uv run hexfare --help` groups them by task.

## Under the hood

The Python dispatch core owns matching, offers, and commitments. The simulator drives it
with recorded inputs; live authorities drive it with socket traffic. The browser adds
investigation, job supervision, and evidence management around that shared core.

- **Recorded evidence:** requests, effects, state checks, failure bundles, and exact replay.
- **Experiments:** greedy/batch matching, historical demand, movement, and frozen road models.
- **Local recovery:** durable authorities, shard workers, fenced ownership, and SQLite journals.

[Design](docs/DESIGN.md) · [Protocol](docs/PROTOCOL.md) · [Research](docs/RESEARCH.md) ·
[Road models](docs/ROUTING.md) · [Recovery evidence](results/phase3/README.md) ·
[Capacity measurements](docs/plans/phase-2-measurements.md)

## Know the boundaries

This is a **local research lab**. Clusters share SQLite on one machine; durable mode protects
against process restart, not machine loss. Durable sessions support only greedy distance dispatch.
There is no public authentication, replicated storage, or sustained service guarantee.

Exact replay requires compatible execution code and dependencies. File integrity, environment
compatibility, and completed verification are shown separately. Live history is diagnostic;
it is not portable exact-replay evidence. Model results are experiments, not claims about
real-world policy effects.

Found something odd? Bring a command, a seed, and a replay. [Contributions welcome.](CONTRIBUTING.md)
