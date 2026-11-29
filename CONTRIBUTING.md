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
