# Verdict: REDESIGN

Hexfare needs a redesign of its user workflow around preserved runs and request-level investigation, while retaining its deterministic dispatch and replay foundations.

The design score is 15/30, with a zero on understandability of the advertised primary investigation. This is not a recommendation to rewrite the entire codebase. The source and runtime checks show functioning dispatch, trace verification, planted-failure replay and small paired studies. The problem is that those capabilities do not form one usable product journey.

## Highest-leverage moves

1. **Useful (#2): Make a named, automatically preserved deterministic run the default entry point, with Create/Open → Run → Inspect → Verify → Export in one workflow.** Evidence: E01, E07, E08; server/host.py:344–345,398–401; web/app.js:187–200; cli.py:62–70.
2. **Understandable (#4): Build request-first investigation with a searchable request list, linked offers/drivers/assignments and an exact event timeline; make the map supporting context.** Evidence: E02, E06; web/app.js:16–31,50–90,182–184.
3. **Useful (#2): Open successful runs, failure bundles and studies through one artifact entry point, landing failures on the invariant and failing event.** Evidence: E03; server/viewer.py:122–134; sim/runs.py:69–74; sim/artifacts.py:19,67–69.
4. **Honest (#6): Correct global-versus-visible counters, chronological history, run-switch state and persistence labels before adding new capabilities.** Evidence: E04, E05, E12; server/host.py:225–230,395; core/dispatch.py:442–445; web/app.js:39–43,116–124,177.
5. **Thorough (#8): Complete the investigation lifecycle with stable keyboard focus, explicit loading/error/retry states, experiment progress and compatible resume.** Evidence: E05, E10, E11; web/app.js:50–62,116–124,177; studies.py:93–95,176–215.

## What to preserve

- Pure typed dispatch transitions and shared runtime semantics (docs/DESIGN.md:8–27; core/dispatch.py).
- Trace/effect/state verification, failure fingerprints, reduction and provenance boundaries (sim/artifacts.py:128–159; sim/runs.py:97–118; provenance.py).
- Immutable successful run directories and checksummed publication (sim/runs.py:16–58).
- Paired demand/fleet comparison rules and explicit model assumptions (studies.py:119–128,205–210; docs/RESEARCH.md:64–89).
- Existing palette and typography as a starting point (web/style.css:1–4). Contrast and frontend dependency weight are not the central defects.
- Local research scope and honest limitations. No requirement for accounts, cloud deployment or real rider apps follows from this audit.

## What to discard or move out of the default experience

- Live unrecorded socket demo as the main onboarding route (E01, E07).
- Driver-only inspection and a noninteractive request/status surface (E02).
- Sampled animation presented as sufficient event investigation (E06).
- Manual path/schema management as the user's navigation system (E03, E08).
- Implementation-phase command names as top-level product information architecture (CLI inventory).
- Cluster operations, road calibration and research configuration competing for attention before a user completes the basic investigate-and-replay loop. Keep these capabilities available as advanced workflows rather than deleting their useful engine work.

## Sequencing and completion criteria

**First, restore trust.** Fix counters/history ordering, stale run identity, invalid selection states, misleading persistence copy, inert live controls and focus loss. Completion means displayed identity and counts match the loaded evidence, all active obligations remain inspectable, and keyboard selection survives updates.

**Then, deliver one complete investigation.** Create a recorded scenario or open an artifact; see a request list and timeline; choose a failed request; understand its failure from recorded evidence; verify and export it. Default scenarios should include a healthy control and the expired-hold failure already present. Completion means a first-time developer completes that loop without source inspection or manual JSON/path editing.

**Then, make repeated work practical.** Add run library, duplicate-and-change scenario, paired comparisons, visible job progress, cancel, retry and compatible resume. Completion means a user can answer which change affected commitment and waiting, identify the denominator/assumptions, and retrieve both underlying runs.

**Finally, integrate advanced runtime workflows if they serve the chosen user.** Cluster inspection, recovery timelines and retention/checkpoint work follow a stable basic loop. Completion criteria must explicitly preserve the local-only durability boundary; no inferred production SLA.

Do not begin with a framework migration, cosmetic dashboard, external map dependency, additional algorithms or more distributed features. None resolves the observed investigation barriers by itself.
