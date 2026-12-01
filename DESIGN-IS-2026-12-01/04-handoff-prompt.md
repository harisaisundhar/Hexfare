```text
/make-plan Redesign Hexfare's developer-facing dispatch laboratory. The current workflow scored 15/30 in a Rams audit, with critical gaps in useful (#2), understandable (#4), honest (#6) and thorough (#8).

Verdict paragraph:
Hexfare needs a redesign of its user workflow around preserved runs and request-level investigation, while retaining its deterministic dispatch and replay foundations.

Why redesign: The default live browser is an observer, while scenario creation, fault generation, evidence preservation, verification and reduction are disconnected CLI workflows. The advertised investigation has no identifiable primary action, and valid failure bundles cannot open in the browser. This is structural, not a styling-only problem.

Primary user: a developer investigating dispatch behavior and reproducing failures. Secondary user: an analyst comparing explicitly modeled policy variants. Primary task: create/open a scenario, run it, locate a request, understand the recorded decisions, verify the evidence, compare a change and export it.

Constraints: existing Python engine and local browser assets; local-only research alpha; no stack migration assumed; no accounts/public deployment or real rider application required; no test-coverage audit. Preserve deterministic evidence semantics. Use source and manual workflow verification to specify acceptance. Existing commands/artifact versions need a compatibility path.

Preserve:
- Typed deterministic dispatch transitions shared by simulator and serving: src/hexfare/core/dispatch.py; docs/DESIGN.md:8–27.
- Trace/effect/state verification, provenance checks, invariant fingerprints and failure reduction: src/hexfare/sim/artifacts.py:128–159, src/hexfare/sim/runs.py:97–118, src/hexfare/sim/minimize.py.
- Immutable checksummed successful bundles: src/hexfare/sim/runs.py:16–58.
- Paired workload identity and honest model assumptions: src/hexfare/studies.py:119–128,205–210; docs/RESEARCH.md:64–89.
- Palette/system typography: src/hexfare/web/style.css:1–4. Existing text contrast is adequate and raw frontend JS is only 12,710 bytes.

Discard from the default structure:
- Unrecorded socket demo as the main onboarding journey: src/hexfare/server/host.py:344–345,398–401. Fails useful (#2).
- Driver-only investigation and inert request/status rows: src/hexfare/web/app.js:16–31,63–90. Fails understandable (#4).
- Manual artifact-schema/path management: src/hexfare/server/viewer.py:122–134; src/hexfare/cli.py:62–70. Fails useful (#2).
- Sampled autoplay as a substitute for exact event inspection: src/hexfare/web/app.js:182–184. Fails understandable (#4).

Top moves, verbatim from the audit:
1. Useful (#2): Make a named, automatically preserved deterministic run the default entry point, with Create/Open → Run → Inspect → Verify → Export in one workflow. Evidence: E01, E07, E08; server/host.py:344–345,398–401; web/app.js:187–200; cli.py:62–70.
2. Understandable (#4): Build request-first investigation with a searchable request list, linked offers/drivers/assignments and an exact event timeline; make the map supporting context. Evidence: E02, E06; web/app.js:16–31,50–90,182–184.
3. Useful (#2): Open successful runs, failure bundles and studies through one artifact entry point, landing failures on the invariant and failing event. Evidence: E03; server/viewer.py:122–134; sim/runs.py:69–74; sim/artifacts.py:19,67–69.
4. Honest (#6): Correct global-versus-visible counters, chronological history, run-switch state and persistence labels before adding new capabilities. Evidence: E04, E05, E12; server/host.py:225–230,395; core/dispatch.py:442–445; web/app.js:39–43,116–124,177.
5. Thorough (#8): Complete the investigation lifecycle with stable keyboard focus, explicit loading/error/retry states, experiment progress and compatible resume. Evidence: E05, E10, E11; web/app.js:50–62,116–124,177; studies.py:93–95,176–215.

Facts that the plan must address:
- A small simulation verified 1,067 events; browser showed 82 snapshots. Event evidence exists separately from sampled animation.
- bugs detects both planted failures, and expired-hold failure replay verifies. view on that valid schema-2 directory exits with 'unsupported or incomplete successful run' because it routes through the schema-3 loader.
- Live feed truncates ID-sorted requests/assignments to 500, then browser derives apparent totals from the slice. Global counters and active records need separate projections.
- Failed study switching leaves old frames playing under the newly selected dropdown. New run state must publish atomically with clear loaded identity.
- Driver selection removes its own focused SVG element. Keyboard activation was observed to leave BODY focused.
- Live default has no cell data despite the visible H3 checkbox and does not use the richer offline modeled journeys.
- Study reports expose paired comparisons and conditional waiting metrics, but browser cards render only commitment fraction/counts/replicates.
- Studies preserve partial output but cannot resume into an existing directory; progress is not surfaced during CLI work.
- Cluster is currently headless and durable mode supports greedy distance dispatch only. Mark capabilities explicitly; do not imply parity.
- Exact replay hashes identify compatible bytes, but bundles do not identify a recoverable source revision/environment recipe.

Redesign priorities:
1. Useful: one developer can finish the complete investigation without editing JSON or reading implementation.
2. Understandable: request history and evidence identity are visible; sampled map, exact trace, inspection and verification are distinct.
3. Honest: counts, labels, persistence, compatibility, model assumptions and partial-study limitations match actual behavior.
4. Thorough: stable keyboard use and actionable empty/loading/error/success/focus/disabled states.

Deliverables for the plan:
- New task-based information architecture: run library, scenario creation, investigation and comparison; advanced operations separately discoverable.
- Primary low-fidelity flow compared to the current demo → terminal → manual path → viewer journey.
- A consistent run descriptor and artifact-opening adapter contract for legacy JSON, successful bundles, failures, studies and campaigns; define honest partial support where needed.
- Minimal local orchestration/read-model boundary around existing engine functions; do not force backend engine logic into a UI rewrite.
- Request timeline and state reconstruction approach; identify which decision explanations already exist, can be reconstructed, or need deterministic diagnostic instrumentation. Do not fabricate missing causality.
- Per-phase target files, dependency order, acceptance criteria and manual verification commands. Address truth/focus bugs first, complete one investigation second, repeated research work third.
- Empty/loading/error/retry/success/focus/disabled/stale state checklist, narrow-screen plan and keyboard path.
- Comparison layout exposing denominators, completion, conditional wait/pickup, utilization, paired changes and uncertainty availability without overstating model conclusions.
- Migration path for current commands and artifacts; cutover criteria for retiring the old default demo and inspector.

Non-goals: public authentication/deployment, replicated multi-machine storage, real rider/driver mobile apps, new matching algorithms, city expansion, a cosmetic restyle or framework migration without workflow need.

Cutover criteria: a first-time developer can open a healthy example, run/open an expired-hold failure, select the request, see the failing transition and invariant, verify the replay, export a portable bundle, and compare a changed scenario. Run identity and counters remain truthful; keyboard focus survives updates; old artifacts still inspect through adapters. Live recording is only promised after a complete compatible ingress capture is implemented, not from snapshots alone.

Guardrails: do not port the old driver-first structure under new styling; do not keep two primary UIs indefinitely; do not add infrastructure/features before the investigation loop works; preserve the engine/evidence/model constraints above.
```
