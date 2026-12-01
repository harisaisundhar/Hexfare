# Contributing

```sh
uv sync --extra serve --extra matching
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
uv run hexfare sweep --seeds 20
uv run hexfare research --policies greedy --seeds 1 --drivers 3 --riders 8 --seconds 10 --out artifacts/research-smoke
```

Keep domain changes free of clocks, sockets, tasks and global randomness. Preserve effect order.
Use a focused regression for any changed commitment, expiry or session rule. Keep tests small during
the alpha; favour a meaningful counterexample over assertions mirroring implementation details.

Report the command, seed, configuration and replay artifact for a simulator issue. Do not attach
private trip data or credentials. Separate algorithmic quality, serving latency and generator lag
when reporting measurements. Keep raw generated artifacts outside Git.

On a captured failure, keep the entire printed bundle directory, including its manifest and
recipe. Run `hexfare replay <bundle>` before reducing it with
`hexfare minimize <bundle> --out <new-directory>`. Share the original and reduced manifests plus
the reduction report. Exact replay requires the recorded checkout; regenerate evidence after source
changes. Only verified root-group deletion warrants a one-minimal claim. An incomplete bundle,
timeout, different failure or exhausted budget never establishes minimality.

Use a hand-authored fixture for adapter tests. Retain source receipts for downloaded data, keep real
trip files outside Git, and label API prefixes and model response assumptions. Research changes
must preserve paired potential-demand/fleet hashes and all-request outcome accounting. Follow
[RESEARCH.md](docs/RESEARCH.md) before making policy or scale claims.

## Investigation workspace

Use `uv run hexfare lab` for the default product journey. The browser assets are native ES modules
packaged inside the Python distribution; no Node installation or frontend build is required.
The implementation contract and audit closure are in [the revamp ledger](docs/plans/lab-revamp.md).

Keep application metadata, titles, indexes and job state outside immutable evidence directories.
Preserve execution-scoped engine sources and canonical snapshot ordering when changing the UI.
Integrity, replay compatibility and completed verification are different states; never merge their
labels. Incompatible artifacts must retain their recorded facts without fabricated exact state.

Validate changes through the three offline presets, request/event navigation, import/export,
cancellation and compatible study resume, plus managed ephemeral/durable/cluster sessions.
Use a small committed ride to verify assignment identity across restart or handoff. Live socket
history is diagnostic and must not be described as portable exact replay evidence. CLI-owned
session controls remain in the terminal; managed browser controls only own their local processes.

Keep checks focused on user-visible correctness and lifecycle boundaries. A coverage expansion,
large benchmark campaign or network dataset download is not a release prerequisite for this revamp.
