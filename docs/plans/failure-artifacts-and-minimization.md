# Failure artifacts and trace minimization plan

Status: implementation resumed by user, 29 November 2026. Baseline: commit `00b90e8`.

Implemented: captured step/check/solver/finalization failures, immutable checksummed bundles, strict
failure replay, shared temporal checks, directed and general synthetic recipes, and supervised
group reduction under greedy and batch policies. The two directed cases reduce their padded
15-step executions to 3 steps. Synthetic reduction preserves dimensions, IDs, keyed draws, ping
phases, fault settings and the original horizon while regenerating dependent events.

Trace storage now spools after 1 MiB, with a 64 MiB trace cap and 1 MiB record cap. Saving,
checksumming and failure replay stream JSONL. Workers send only metadata through stdout and reuse
a trial file, retaining the best candidate separately. Budget stops, oversized records, solver
exceptions, subprocess timeouts and cancellation have focused regression coverage.

The single-authority lab increment adds execution-scoped hashes, streaming successful run bundles
and historical recipe reduction. Remaining: durable interrupted-run
journals, richer fault-root reduction and complete CLI divergence exit
classification. These are separate increments; they do not block the implemented diagnostic path.

This is the next increment of the existing single-authority alpha. It completes the diagnostic
path around the working dispatcher, simulator and two directed mutants. The runtime, dependency
lock and single-authority release scope remain the baseline.

The goal is a concrete debugging workflow: a failed run preserves its evidence, another engineer
reproduces the same failure, and a bounded reducer removes unnecessary scenario inputs without
changing the failure being investigated. Existing successful v1 simulation files stay readable.

## 1. Current implementation and the gaps to close

The original source review established these starting points at `00b90e8`. The capture, recipe and
reduction gaps listed here have since been addressed above, including scoped execution provenance:

- `sim/world.py`, `Recorder.apply`: `check(actor)` runs before the row is appended. If a check
  raises, the event that triggered it is missing from the retained tape. If `step()` raises, its
  input and any partial state changes are also not recorded as an attempted step.
- `simulate()` raises event-budget and final liveness failures outside the recorder. No returned
  result reaches `cli.write_json()` in those paths.
- `cli.py`: failures are reduced to an error string and exit status. A sweep writes its aggregate
  only after all seeds finish, so an early failure loses the partial aggregate receipt.
- `sim/bugs.py`: the expiry and stale-session predicates run after `Recorder.apply()`, outside the
  normal checker interface. The corpus currently saves a clean control schedule, not a complete
  failing execution with its mutant identity and observations.
- `replay()` checks expected effects, state hashes and the final digest of successful v1 files.
  It does not have a contract for an expected failure, its phase, a mutant, or a finalization check.
- `Dispatcher._id()` uses a counter. Removing an earlier ride changes subsequent generated hold,
  window and assignment IDs. Removing arbitrary recorded `Accept`, `Complete` or `Timer` rows can
  also create inputs that the simulator could never generate.
- `provenance()` records useful package and source hashes, but the source digest also includes
  browser assets. A CSS change must not be confused with a changed dispatch failure.

The next feature therefore needs a failure representation and an execution oracle before it
needs a reduction algorithm. The domain state machine does not need a new ID allocator or storage
engine to solve these diagnostic problems.

## 2. Decisions for this increment

### Preserve three distinct operations

**Exact replay** re-executes the original recorded ingress in its original order, including
recorded solver completions. It compares observed transitions, expected effects where available,
and the recorded failure. It does not invoke a native solver to reconstruct an already recorded
answer.

**Scenario reevaluation** rebuilds an execution from a recorded recipe under an explicitly selected
implementation or mutation configuration. New effects and IDs are expected. It is the operation
used for controls and, later, checking a fix under changed source.

**Minimization** repeatedly reevaluates subsets of stable recipe inputs. It preserves an explicitly
defined failure fingerprint; it does not compare each candidate against the original effects or
require the original trace digest. Every accepted candidate receives its own fresh trace and digest.

Blind deletion of rows from the old concrete ingress tape is excluded. Legacy v1 files can still
be replayed, but their embedded `Scenario` alone cannot reliably reconstruct directed actions,
manual interventions, checker observations or every external solver decision. They are not
automatically eligible for causal minimization.

### Keep the existing architecture

Use the same `Dispatcher.step()` and the existing Python event/effect records. Keep all files,
subprocesses, clocks used for timeouts and artifact naming outside `core/`. Share one observation
and execution path between ordinary simulation, directed mutation cases and reduction workers.
No broker, database, asyncio replacement, new testing framework or copied reducer implementation
is required.

Initial reduction is sequential and deterministic. Parallel candidates, parameter shrinking,
geographic simplification, UI integration, server-crash recording and distributed traces are later
extensions. The existing live demo does not need to be stopped or modified for this planning task.

## 3. Failure identity and observation contracts

### Stable failure descriptor

A structured descriptor names `category`, `check_id`, `check_version`, `phase`, `subject_roots`,
`operation_kind` and `mutation_id`. Categories distinguish invariant violations, domain assertions,
unexpected step exceptions, solver failures, harness limits and recording failures.

Phases are `before_step`, `step`, `after_step`, `finalize`, and `harness`. A failure at expiry must
not silently become a different failure in finalization. `subject_roots` are stable input IDs such
as the original rider and driver identifiers, not generated hold IDs, file line numbers or error
message text. Preserve a normalized exception class and symbolic assertion/check site where needed.

The default reduction fingerprint combines category, check ID/version, phase, operation kind,
mutation ID and the original subject roots. Actual times, line numbers, trace hashes and generated
hold/assignment IDs stay in evidence rather than the matching key. Broader equivalence is a later
explicit option, never an automatic fallback when reduction stalls.

### Shared temporal observers

Introduce a small observer interface that receives the event, pre-step facts, returned effects
when available, post-step state, and finalization signal. Continue running the current global
obligation checks. Move the two existing directed predicates into registered observers:

- `LIVE_HOLD_REQUIRED` records the pre-step hold/session/deadline and rejects commitment at or
  after expiry. It must allow the legitimate idempotent response for an already committed hold.
- `SESSION_FENCE` compares the relevant pre/post driver state when a stale session issues a command.
  Diagnostic error effects are allowed; changes to the driver's domain state are not.

These observers are independent of the mutant's own mutated fields after the transition. Run them
through the same execution path in simulation, strict replay and reduction. Use a deterministic
checker order and stop at the first failure. Do not build a generic plugin system.

Final liveness checks are also registered and replayable. An explicit host observation marks the
end of a completed drain; it is not a new event sent into the dispatcher. A trace ending because
recording failed or a worker was killed is never interpreted as a fair completed drain.

### Mutation and natural-failure controls

Select mutants only by an internal allowlisted registry ID. An artifact never supplies a Python
import path or command to execute. Preserve the existing two isolated subclasses; do not introduce
mutation switches into the normal server.

For a mutant, the original and reduced recipes must reproduce the intended fingerprint three
times, and the exact same retained recipe must be healthy under the unmutated implementation.
The clean control is reevaluated: its effects need not equal the mutant's effects.

A natural failure of the unmutated implementation has no pretend clean control. Preserve it as
a real failing regression. A later changed-code comparison can demonstrate a fix without claiming
it is an exact replay of the previous code.

## 4. Artifact format and persistence

### New format without breaking successful v1 files

Introduce version 2 failure bundles with an explicit `artifact_kind`. A bundle has four required
files with fixed names:

1. `manifest.json`: schema version, kind, run identity, completeness, failure descriptor,
   provenance, configuration, fixed horizons and budgets, file sizes and SHA-256 checksums.
2. `recipe.json`: stable root actions, deterministic world settings, decision overrides, mutation
   and observer selections, and the enabled-root mask.
3. `trace.jsonl`: ordered attempted steps and finalization observations, with effects and state
   evidence where available.
4. `failure.json`: exact failure descriptor, triggering input or finalization observation,
   the last completed sequence, and bounded state/exception diagnostics.

An optional human-readable `summary.txt` contains a replay command and a short causal tail. Browser
frames are optional derived material; omitting them must not affect replay or the reducer.

A minimized bundle has the same executable structure plus `reduction.json`, which references the
original bundle identity, original/retained root IDs, budgets, candidate outcome counts, verification
results and the reduction status. Original evidence is immutable and remains separately replayable.

### Capture the failing operation

Before invoking `step()`, retain the input, virtual time, stable sequence and minimal pre-step
observations in the capture context. After a return, retain the ordered effects before invoking
post-step checks. If a step or checker raises, seal an attempted-step record with the failure phase.

If `step()` raised, effects may be unavailable and the actor may have changed partially. Mark those
facts explicitly; never synthesize an empty successful effect list or treat that partial snapshot
as a restart checkpoint. Exception formatting or snapshot serialization is best effort and cannot
replace the original failure if it also raises.

Event-budget, solver and finalization failures use this same capture context with their own phase.
Expected dependency/solver errors are distinguished from arbitrary dispatch exceptions. Real
wall-clock timeouts are harness outcomes, not evidence of a dispatch invariant violation.

### Bound memory and output

Use a host-owned spooled JSONL trace: keep the first 1 MiB in memory, then spill into an OS-owned
temporary file. The diagnostic hard cap is 64 MiB of trace data per run and 1 MiB per record.
The compact offset index uses eight bytes per event. Retain the simulator's two-million-event cap
as a separate budget; stop at whichever applies first. The spool is process-owned temporary storage,
not a durable crash journal. Publication stages the bundle inside the selected artifact filesystem.

Trace limits and file byte counts are explicit in the manifest. Before a step, reserve space for
one maximum-sized record plus a terminal observation. A conservative byte-budget stop records
`TRACE_BUDGET` before executing another input; this complete execution is replayable, but resource
failures are excluded from reduction. A single oversized record or spool write failure produces an
`incomplete-<id>` bundle with `complete: false`, `capture_error.json`, the retained prefix and the
original failure descriptor when available. Never advertise that prefix as an exact reproducer or
pass it to the minimizer. Successful v1 export and optional viewer frames still materialize; trace
limits bound retained event data, not actor state, a single transition's allocations or total RSS.

These values are configurable implementation starting points. They should be calibrated against
the existing default 100-driver/160-rider run before larger scenarios. A bounded reducer never
keeps a full trace for every rejected candidate in memory or on disk.

### Finalization and interrupted writes

Write under a new `.partial-<id>` directory inside the chosen artifact root. Flush and synchronize
the required files, write the manifest last, then atomically rename to a unique finalized bundle
directory on the same filesystem. Synchronize the parent directory on supported platforms before
reporting durable artifact completion. Do not overwrite an existing bundle or the original trace.

Replay validates the known file set, required fields, declared sizes and checksums before execution.
Checksums detect corruption; they do not authenticate third-party artifacts. Unknown major schema
versions and incomplete bundles receive explicit diagnostics, not best-guess replay.

On disk-full, serialization or permission failure, preserve the first execution failure in stderr,
report the secondary recording error and the partial directory if one exists, and exit unsuccessfully.
If writing evidence is impossible, the tool must not claim that an artifact was saved. Persistence
here protects diagnostics; it adds no crash-recovery guarantee to ride assignments.

### Provenance and compatibility

Preserve the existing package/whole-source digest and add a scoped execution digest covering the
core, geography, solver adapter, simulator, observers and schema semantics. Separate presentation
assets from this digest. Record Python and relevant library versions, H3 binding/C-library versions,
configuration hash, recipe hash, observation-schema version, Git commit when available and a dirty
execution-source marker. A commit alone is insufficient for a dirty working tree.

Exact replay checks compatibility before comparison. A missing solver installation can be harmless
for a tape that reuses recorded solver results, but recipe reevaluation with batch matching requires
the actual solver. Exact tape verification and semantic reevaluation report different modes.
Changing code requires an explicit reevaluation mode; it must not be labeled a successful original
replay merely because some similarly named assertion fires.

## 5. Reduction recipe and causal validity

### Stable inputs, regenerated consequences

Preserve each exogenous root's original identity, timestamp, payload, order and actor ID. Directed
recipes store root records. Synthetic recipes store the original `Scenario`, `Config`, mutation
identity and `enabled_groups`; the pinned generation code derives roots from those fixed inputs.
Driver groups use `d00000` IDs and own registration plus their ping chain. Request groups use
`r000000` IDs and own the original arrival plus duplicate deliveries. A mask never recomputes ping
phases using the reduced fleet size. `offer_delay_us` optionally fixes reply latency and
`timer_delay_us` delays timer delivery without changing the core's logical expiry comparisons.
Retained driver/rider IDs are never renumbered. Keep the original random seed, generation algorithm,
world model, configuration, observation horizon and drain policy fixed during reduction.

The world runner regenerates timers, offer replies, completions and solver jobs from effects of
the retained roots. A generated `Accept` uses the hold ID just emitted by that candidate run;
it does not copy a numeric hold ID from the old tape. A generated timer exists only if that
candidate emitted its schedule effect. This removes the need to alter `Dispatcher._id()`.

The current seeded draws already key offer behaviour by request and driver. Materialize explicit
decision overrides only for directed boundary cases: for example, accepting at `hold.expires_us`,
re-registering a named driver, or sending a ping with a captured previous session. Each such action
has a declared semantic dependency, not an arbitrary callback or serialized Python expression.

Root ordering and the scheduler's `(time_us, sequence)` tie-break remain deterministic. A reduced
execution may have different descendant sequence numbers and generated IDs. Its claim is that
the same domain failure survives under a valid smaller scenario, not that every original event
keeps its position.

### Allowed reduction units

First implement deletion of complete root operation groups: a rider request and its duplicate
delivery roots, or a driver registration together with its workload-generated ping stream. Do not
accept a changed subject fingerprint. The final deletion sweep tries each remaining group,
including subjects, to establish necessity. Explicit fault or decision overrides form a second
root class once their dependencies are represented; current timing settings stay fixed.

Validate dependencies before a trial. A retained directed action requiring a removed registration,
hold or assignment is `UNRESOLVED`. Do not silently redirect it, remove additional inputs without
reporting them, or count a resulting lookup exception as the target bug. For ordinary descendants
that are no longer emitted, there is simply no event to deliver.

Minimization fixes surviving root payloads and times. It does not compress time, reduce patience,
change driver supply implicitly, regenerate positions from new ordinal IDs, or shorten the drain
to manufacture a liveness failure. Root deletion intentionally changes the workload; only the
surviving inputs and model assumptions remain identical. Paired policy comparison has a different
requirement to keep the whole workload fixed.

### Batch solver boundary

Strict replay always uses recorded `BatchResult` or `BatchFailed` inputs. A candidate whose graph
changes needs a result for its new graph; old solver pairs cannot be transplanted.

The reducer now supports greedy and batch synthetic recipes. Every batch candidate solves its new
graph; solver outputs are not transplanted or cached across graphs. Source, Python, H3, SciPy and
NumPy versions must match for batch reevaluation. Three identical original digests must match the
recorded trace, and three reduced digests plus strict bundle replay must agree before claiming
minimality. The focused batch acceptance case removes irrelevant roots while preserving an expiry
failure and passing the healthy control. There is no cross-version tie-order guarantee.

Strict replay reuses recorded batch results and does not require the solver environment, unless the
recorded failure occurred inside the solver itself. Solver exceptions can be captured/replayed;
infrastructure/resource/solver failures remain unsupported minimization targets in this increment.

## 6. Predicate, algorithm and bounded execution

### Three-valued candidate result

- `TARGET`: the first observed failure has the exact required fingerprint within the fixed horizon.
- `CLEAN`: the candidate is valid and completes all applicable checks without that failure.
- `UNRESOLVED`: invalid dependencies, incompatible environment, another earlier failure, worker
  timeout/crash, recorder limits, or inability to establish an expected complete drain.

Only `TARGET` is accepted as a reduction. Record the reason for every unresolved result. Never
relabel a timeout or generic storm as detection of a domain-safety bug. Harness-budget failures
are captured, but are outside the first reducer's supported target categories.

### Deterministic reduction order

1. Verify the original complete bundle and reevaluate its full recipe three times. Require the
   same target fingerprint and a stable execution digest in the compatible environment.
2. Check the empty removable-root mask. If the target is present without removable inputs, report
   `intrinsic_failure`; do not pretend a large scenario is necessary or run ddmin unnecessarily.
3. Partition removable root groups deterministically. Try subsets and complements in stable order,
   accepting only a strictly smaller `TARGET` mask. Increase granularity when no reduction succeeds.
4. Run a final single-group deletion sweep. An accepted deletion restarts that sweep, because a
   later deletion can make a previously necessary group unnecessary. Stop at a fixed point or budget.
5. Reevaluate the retained candidate three times, build its fresh bundle, and strictly replay that
   bundle. For mutants, also run the unmutated control with the same retained recipe.

This follows delta debugging's restricted minimality model: 1-minimal is not a globally smallest
counterexample. [Zeller and Hildebrandt, 2002](https://www.st.cs.uni-saarland.de/publications/files/zeller-tse-2002.pdf)

Use status `one_minimal` only when each allowed single-group deletion was actually resolved and
shown not to preserve the target at the final fixed point. If any deletion is unresolved, report
`reduced_with_unresolved`; if a budget expires, report `budget_exhausted` and preserve the best
verified candidate. State the root-group definition alongside the status. Do not claim row-level,
parameter-level or global minimality.

### Budgets and cancellation

Initial defaults: at most 200 candidate executions, 60 seconds total wall time, five seconds per
candidate, and the fixed event/trace caps. Preflight verification, final replay and controls count
toward the same total budget. A large original that cannot verify within those limits requires
explicitly larger limits; it is not silently retried forever.

Run candidates in a bounded child worker so native solver/runtime hangs cannot trap the parent.
On timeout, terminate the owned worker, wait a short grace period, then force termination if needed;
close its pipes and release resources before the next trial. Do not poll without a deadline or
dispatch unbounded concurrent trials. A small fixed worker protocol is sufficient; no worker pool
or remote job service is needed.

Cache only healthy outcomes by execution/observer/configuration identity, recipe hash and retained
root mask. Do not cache resource-contention timeouts as semantic results. Save only accepted best
candidates and a bounded attempt log. On cancellation, stop new trials, terminate the current worker
and preserve the last independently verified candidate; an interrupted minimization is not completed.

Deterministic interestingness and finite execution budgets are also lessons from C-Reduce's own
implementation guidance. The project should reuse those principles rather than add C-Reduce as a
Python runtime dependency. [C-Reduce source](https://github.com/csmith-project/creduce/blob/master/creduce/creduce.in)

## 7. Proposed CLI and workflow

All commands below describe future behaviour; none is added by this planning change.

`sim` and `sweep` gain `--failure-dir`, defaulting to ignored `artifacts/failures/`. Success v1 output
and existing replay commands retain their current meaning. On failure, the tool seals a unique
bundle before returning and prints a copyable replay command. The successful `--out` file is not
silently replaced with an incompatible failure format.

`replay <path>` detects either a legacy successful v1 JSON file or a v2 bundle manifest/directory.
A v2 expected failure returning the exact recorded failure is a successful replay operation. A
healthy run where failure was expected, a different failure, or mismatched effects/digest is divergence.

`minimize <bundle> --out <new-directory> --max-runs 200 --max-seconds 60` writes a separate reduced
bundle and structured reduction report. Existing destinations are rejected. A naked v1 input file
or unsupported recipe gets an actionable diagnostic and no misleading output bundle.

`bugs` gains the same bundle path reporting and routes both existing mutants and clean controls
through the common observation runner. The serving CLI cannot select a mutation.

Target exit contracts (divergence classification remains a follow-up; current CLI reports general
invalid/replay errors as 2 and supports interrupted reduction as 130):

- `sim`/`sweep`: 0 for healthy completion, 1 for captured execution failure, 2 for invalid invocation,
  incompatible setup or recording failure. Preserve execution failure details if recording also fails.
- `replay`: 0 when the recorded expectation is verified, 1 for divergence, 2 for invalid/incomplete
  input or incompatible setup.
- `minimize`: 0 only for verified `one_minimal` or `intrinsic_failure`; 1 for a useful but incomplete
  reduction, unresolved verification, or failure to reproduce; 2 for invalid/unsupported input.
  Ctrl-C uses 130 after worker cleanup and best-result preservation when possible.

A sweep finalizes a per-seed receipt as it goes and preserves any failure bundle immediately. Its
aggregate reports attempted/completed/failed seeds and points to the failing seed. The default stops
at the first failure; continuing after failures is a later explicit option. Never emit `violations: 0`
for a partially failed sweep.

## 8. Implementation order and minimal acceptance evidence

### F1 Structured observations and capture boundary

Touch `sim/checks.py`, `sim/world.py` and `sim/bugs.py`. Add stable failure descriptors and the small
observation interface; share the existing predicates. Preserve the triggering input and distinguish
step, post-step and finalization failures. Keep successful v1 replay behaviour available.

Acceptance: one post-step violation includes its event/effects; one exception raised by `step()`
includes the attempted input with effects marked unavailable; the expiry and stale-session mutants
reach the common observers and the clean implementations remain healthy.

### F2 Bundle persistence and strict replay

Add `sim/artifacts.py`; extend existing CLI routing and provenance. Specify the v2 schema in docs
and a small schema fixture. Implement staged finalization, file hashes and failure-aware replay.
Preserve partial sweep receipts. File writes remain in host/CLI code.

Acceptance: round-trip one natural/direct failure bundle and both mutant bundles, reject a changed
checksum and unsupported schema, preserve original failure details when a write is deliberately
denied, and keep a successful v1 file replayable. No broad test suite expansion is needed.

### F3 Stable recipes and reevaluation

Add `sim/recipe.py` for root records/validation and minimally factor the existing world scheduling
into a runner accepting a recipe and mask. Reuse the effect interpreter; do not make a second
independent simulator. Directed actions use a tiny allowlisted vocabulary of causal references.

Acceptance: the original full recipe reproduces the captured failure; deleting an unrelated earlier
ride can change generated counter IDs without creating stale-ID errors; surviving root IDs/times
and the fixed horizon remain unchanged; both clean controls run through the same path.

### F4 Budgeted reducer

Add `sim/minimize.py`, the internal child-worker entry point and `minimize` CLI. Implement stable
root-group ddmin, a final deletion sweep, caching and a structured best-result report.

Acceptance: a padded version of each existing directed case loses its irrelevant roots, reproduces
the intended failure three times and passes its clean control. A different failure, timeout,
missing dependency or malformed candidate is never accepted. A deliberately nonterminating worker
is stopped within its deadline and the last verified candidate is retained.

### F5 Documentation, packaging and handover

Update README/CONTRIBUTING with actual commands only after implementation passes. Include the
new schema fixtures in wheel/sdist as appropriate and ensure no private/generated bundles enter
the distribution. Record progress with exact results and remaining capability limits.

Keep the focused regression suite. Add compact cases covering the contracts above,
sharing fixtures instead of adding one test for every manifest field. Run the existing small sweep
and a clean package smoke once after integration. Do not begin a new 1,000-seed hunt or 10K-socket
benchmark as a prerequisite for this diagnostic increment.

## 9. Progress alignment and review gate

The alpha remains anchored at `00b90e8`; `a4efdc6` added the initial F1–F5 diagnostic path. This
increment extends F2–F4 with bounded streaming capture, synthetic/batch reduction and supervised
stop handling. F5 documentation follows the shipped behaviour above. Historical data, surge
evaluation and distribution stay behind this increment in the existing roadmap.

For subsequent changes, preserve these four design properties:

1. The failing input survives every supported failure phase without fabricating effects.
2. Exact replay and reduced-scenario reevaluation have different comparisons and result labels.
3. Removing a root cannot leave a hand-edited generated hold/timer/assignment reference behind.
4. Every trial, verification pass and worker has a finite budget and honest incomplete status.

This plan makes the next implementation bounded and reviewable. It does not assert that an
untested design is perfect, or require open-ended refinement before useful work can resume.
