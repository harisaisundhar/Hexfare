# Hexfare investigation workspace

Implementation contract and acceptance ledger, 1 December 2026. The primary user is an
engineer investigating dispatch behavior. The application remains a local browser app.
Recorded scenarios, ephemeral serving, durable single-authority serving, and local
clusters share navigation; mode capabilities remain explicit.

## Journey and layouts

`Run library → New scenario / Open evidence / Start session → Request → Event → Verify / Reduce / Compare → Export`.

- Library: persistent navigation, primary create/open/start actions, searchable run cards,
  archived filter, jobs with progress and cancellation. Empty state points to presets.
- Scenario: baseline/failure presets, small editable form, advanced timing/model settings,
  prepared input selection, validation and dependency errors before launch.
- Investigation: persistent evidence header, request table, exact event timeline, participant
  before/after state, linked entities, optional sampled map. Selection is in the URL.
- Comparison: selected runs and baseline, raw denominators/outcomes, conditional wait,
  completion/utilization, paired/descriptive/source-version classification and assumptions.
- Live: same request/event layout, health/freshness/sequence, freeze-view control, shard
  state, supported restart/handoff/reconnect actions. Diagnostic export is not exact replay.

All screens distinguish loading, empty, failure, retry, disabled and stale state. Loading
a new run must not publish its identity above an old map. Keyboard selection is persistent.

## Boundaries and preserved APIs

`Dispatcher.snapshot()` remains canonical and ID-sorted. Dispatch, generation, matching,
observers and execution-scoped modules were not changed by this application work. The
baseline execution hash is
`5a1de135d6a9396bc7c45aedab4fede47883bd3359c9d5a194e9e73539d1e8b4`.

Application files live in `src/hexfare/lab`; browser assets remain packaged native modules.
`Lab` owns a separate SQLite catalog, immutable submitted recipes, unique attempts, and
one supervised computation queue. Managed authorities have their own owner loop and ledgers.
HTTP handlers never mutate authority dictionaries. The workspace has an exclusive OS lock.

Reuse: `scenario_recipe`, `historical_recipe`, `directed`, `evaluate`, `run_to_directory`,
`load_run`, `load_bundle`, `replay_run`, `replay_bundle`, `Recorder`, `minimize`, `paired_summary`,
study `_finish`, data/road preparation functions and existing worker/gateway ownership.
Directed healthy controls use an explicit application adapter, not a fabricated world run.

Application envelopes store title/specification, original recipe, source revision/dirty
state/environment, and relationships separately from original evidence. Canonical evidence
formats are unchanged. Input IDs resolve to copied, frozen inputs before study execution.
Browser workers receive managed recipe filenames, not arbitrary executable commands.

## Capability matrix

| Input | Recorded inspection | Exact state/verification | Rerun | Reduction |
|---|---|---|---|---|
| Legacy successful JSON | Yes | Compatible recorded environment | Original inputs required | No |
| Successful bundle v3 | Yes | Compatible recorded environment | Preserved recipe required | No |
| Failure bundle v2 | Yes | Compatible environment; all observation phases supported | Valid recipe required | Supported domain failures only |
| Directed healthy control | Yes | Compatible environment | Preserved healthy recipe | No |
| Study | Report and individual arms | Verify completed arms | New study / compatible resume | Individual supported failures |
| Virtual campaign | Recorded schedule/results | Existing campaign verifier | CLI campaign workflow | No |
| Managed live session | Bounded diagnostic history | No portable exact-replay claim | New managed session | No |

Integrity, compatibility and completed verification are independent fields. Incompatible
evidence retains recorded events/effects/metadata. Participant reconstruction is a worker
job using the recorder and the full failure-observation vocabulary. It compares each row,
does not restore hash-only checkpoints, and retains at most 16 disposable state results.
Greedy alternatives not recorded in the trace are not invented as causal explanations.

## Public application contract

`server(workspace, port, open_paths, *, sessions_provider=None, metrics_provider=None)`
starts the loopback server; `run(...)` provides the blocking CLI lifecycle. Bootstrap can
identify an initially opened run or attached CLI authority. Packaged modules use hash routes.

`/api/v1/bootstrap`, `/runs`, `/runs/{id}/{requests,events,state,frames,export}`,
`/jobs`, `/jobs/{id}`, `/assets`, `/compare?left=…&right=…`, and
`/sessions/{id}/{requests,events,frames,export}` are read routes. State reconstruction is
queued and its status is polled; recorded single-event lookup uses `events?event_index=N`.

POST resources create runs, imports, studies, preparations and sessions; typed run actions
verify/reduce/rerun/archive/rename, job actions cancel/retry/resume, and session actions
stop/restart/handoff/reconnect. Mutations require JSON, a matching Host/origin, session token
and idempotent operation ID. Browser resource lookup uses registered IDs. There is no CORS
wildcard or arbitrary shell/process execution endpoint.

Jobs persist queued/running/cancelling/cancelled/succeeded/failed/interrupted state. A terminal
job is published after its run and related evidence are available. Failed verification does
not erase a completed execution. Study retry attempts use new locations; resume validates
specification, frozen inputs/environment and completed bundle verification. A changed study
is new work. Cancellation signals and reaps the owned process group, including arm workers.

ZIP import rejects traversal, links, duplicate names, oversized members and undeclared export
files. Export carries checksums, the submitted recipe and related healthy controls; importing
does not inherit a verified badge. Original evidence is not rewritten. Limits are 64 MiB per
evidence file, 256 MiB extracted/import total, 2,000 archive members and 96 MiB HTTP JSON body.

## Phase and audit acceptance ledger

| Phase / findings | Implemented behavior | Verification |
|---|---|---|
| 0 contracts | This contract, layouts, capability matrix and API map | Source/API review |
| 1 trust: E04/E05/E11/E12 | Global counters, bounded chronological projections, stale/identity state, stable focus, launch/producer health | 601-record projection/index checks; browser state/focus checks |
| 2 workspace: E01/E08 | Catalog, library, immutable attempts, imports, jobs, archive and URLs | Real worker idempotency/persistence/import checks |
| 3 authoring: E01/E07/E08 | Three no-network presets, preserved recipe, healthy controls and validated settings | Baseline and both planted failure journeys |
| 4 debugger: E02/E03/E06/E14 | Failure opening, request/event indexes, compatible participant state, verification/reduction/export, source receipts | Failure→control→state→export/import→verify; incompatible environment inspection |
| 5 runtime: E12/E13 | Shared session facade, three runtime modes, bounded inspect RPC, scoped live event keys, restart/handoff/reconciliation | Actual local authorities and cluster process recovery |
| 6 repetition: E09/E10 | Detailed reports/comparison, visible arm progress, cancellation/resume, frozen data/roads | Interrupted study after a completed arm, resumed 10/10, original manifest unchanged |
| 7 migration | CLI/shared-shell integration, packaged assets, revised onboarding | CLI/browser/package acceptance |
| Resource boundary: E15 | Bounded projections/history/cache and visible capacity limits | No sustained-capacity or checkpoint claim |

Focused backend checks live in `tests/test_lab.py`; live checks in `tests/test_lab_live.py`.
The backend regression path uses real worker processes and immutable bundle verification,
not an alternate dispatch implementation. Existing engine regressions remain applicable.

Release acceptance requires recorded failure investigation, portable evidence, a recoverable
study, live freshness, and actual cluster assignment retention. The root implementation
review records final browser, installed-package and full-suite outcomes separately.

## Explicit limitations

Exact live capture across every runtime is not implemented or implied. Cluster storage is
one-machine shared SQLite; durable modes retain greedy-distance dispatch. Historical downloads
use the existing bounded coordinate-era adapter and model claims remain qualified. No public
accounts, remote deployment, arbitrary event editor, new matching algorithm, checkpoint
restoration or sustained performance guarantee is introduced.

## Follow-up journey audit: reruns, portability and source receipts

The post-implementation audit exercised the application service in isolated temporary
workspaces, including real preparation/execution workers. Three additional issues were fixed:

- Edited reruns now distinguish omitted input overrides from explicit clearing. Omission keeps
  the prior prepared inputs; `null` or an empty selection removes both the registered ID and
  its frozen path. Removing roads also removes inherited calibrated-profile and road-only
  settings. A blank slowdown no longer becomes an invalid numeric override. The original
  run and recipe remain unchanged.
- Calibration imports are dispatched before the generic dataset-hash branch, since a valid
  calibration receipt contains both hashes. A prepared calibration now survives ZIP export
  and import with its type and checksum intact.
- Source receipts obtain Git revision/dirty state from the verified package source checkout,
  never the caller's working directory. Installed copies without a source checkout explicitly
  record an unknown revision and dirty state rather than borrowing another project's commit.

Regression evidence: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_lab.py` passed
**18 tests**, including calibration portability, partial-versus-cleared historical/road
reruns, and source attribution from an unrelated working directory. Ruff and formatting
checks passed. The canonical engine execution fingerprint remains the baseline above.

### Browser selection and asynchronous state

The browser audit additionally corrected three investigation failures:

- Scenario forms now submit explicit clearing values for removed dataset, graph and profile
  selections, matching the backend's omission-versus-clear contract rather than silently
  retaining an earlier run's inputs.
- Request/event pagination and reconstructed-state responses are tied to the current
  selection and query generation. A delayed response cannot replace a newer selection's
  evidence or leave the selected event on the wrong page.
- Entity inspection checks the participant state before a transition as well as after it,
  so an offer removed by acceptance or expiry remains inspectable at the relevant event.

Four interaction probes against the actual JavaScript modules passed. Browser checks also
covered the recorded investigation flow, keyboard focus, deep links and narrow-screen layout.

### Live history, concurrent controls and recovery receipts

Four runtime issues found during the follow-up audit were corrected without changing the
dispatch engine:

- Durable authority restart retains the original bounded request/event history and authority
  event keys. Events recorded by the previous authority are not relabeled as new events.
- Concurrent controls and reads are serialized on the owning runtime. A stop racing with
  restart cleans up the replacement authority instead of leaving managed processes alive.
- Stopping, reopening and exporting diagnostics retain the bounded history beyond a single
  200-event HTTP page. Pagination is not mistaken for the complete retained session history.
- Recovery receipts paginate the complete active-assignment inventory rather than checking
  only the first 100 records. They report the actual checked count and scoped assignment and
  request identities. When the inventory is empty, `assignments_preserved` is `null` with an
  explicit retention-check explanation; absence of an active assignment is not a retention
  success claim.

The focused live regression suite passed **14 tests in 2.04 seconds**, including restart
history identity, concurrent restart/stop cleanup, retained diagnostic pagination, and
active-assignment checking after a long completed history.

### Validation scope

The full-suite checkpoint for this audit passed **94 tests with one skipped**; the focused
runtime checks above cover the subsequent recovery-receipt change. Static checks and the
engine fingerprint check also passed. The audit exercised local fixture preparation,
recorded evidence, and local socket/process workflows. External network downloads were not
exercised in this pass. These results establish the checked workflows and regressions, not
literal perfection or a guarantee that no other defect exists.
