# Hexfare: product and workability evidence

Audited 2026-12-01. See [scope](00-scope.md). Priorities mean: P0 = incorrect or ambiguous evidence that undermines trust; P1 = prevents a primary investigation; P2 = materially slows repeated use. These are product priorities, not security severity ratings. Source paths below are repository-relative; line numbers refer to the audited checkout. Product source was not modified.

## E01 — The entry point is a spectator experience (P1)

**Evidence:** README.md:5–7 promises running a city, injecting a fault and tracing a ride. README.md:24–29 sends the user to `demo`. server/host.py:344–345,398–401 creates a live Dispatcher/Host and synthetic clients, without a simulator Recorder or saved run. web/app.js:187–200 only connects and subscribes. web/index.html:18–60 contains no create-run, fault, save, open-artifact, verify or minimize action.

**Observed:** A 60-driver demo starts and displays live counts, dots and statuses. Its Pause/Step controls are hidden. Selecting a driver exposes connection session, location sequence, coordinates and assignment ID. The browser offers no next step into saved evidence.

**Consequence:** The default experience cannot complete the advertised investigation. Seeing an interesting live event does not give the user a recorded trace to replay afterward. This is a workflow architecture problem; restyling does not fix it.

**Solve:** Make the default an automatically preserved deterministic scenario with a named run. Provide Create/Open → Run → Inspect → Verify → Export. Keep live socket serving as an explicitly separate mode unless and until complete ingress recording is implemented and verified. Do not claim that sampled live snapshots alone constitute replay evidence.

## E02 — The request, the central question, cannot be investigated (P1)

**Evidence:** web/app.js:16–31 inspects only drivers. Driver circles alone have selection handlers (:50–60). Request dots (:63–66), assignment paths (:68–84), and decision rows (:85–90) are not interactive. Failed/cancelled/no-supply request dots are explicitly excluded (:63). Details omit a linked request and chronological decision history.

**Consequence:** A user cannot choose a failed ride and ask why it failed, why one driver was chosen, what other offers occurred, or when the hold expired. The interface removes several of the most interesting failures from its main visual surface.

**Solve:** Add a searchable request table, status/reason filters and linked request → offer → driver → assignment history. Show timestamped events, deadlines, holds, acceptance and state changes. Add candidate explanations only where recorded or deterministically reconstructable; label unavailable evidence instead of inventing a causal explanation. Use the map as supporting spatial context.

## E03 — Failure bundles do not open in the inspector (P1)

**Evidence:** sim/artifacts.py:19,40–54,67–69 writes schema-2 failure artifacts containing recipe, trace and failure metadata. server/viewer.py:122–134 sends every directory/manifest to sim/runs.py:61–94, which accepts schema-3 successful runs only. Failure bundles do not contain the successful-run viewer frames.

**Reproduced:** Ran `bugs`; both planted cases were detected. `replay` on the expired-accept failure returned `verified: true`, `LIVE_HOLD_REQUIRED`, 15 events. `view` on the identical directory exited 2 with `hexfare: unsupported or incomplete successful run`.

**Consequence:** The strongest failure-evidence feature is disconnected from the interface. The error even describes a valid failure as an invalid successful run.

**Solve:** One artifact opener that detects success, failure, study and campaign. A failure view must open on the failing event and invariant, link involved actors, expose the trace, and reconstruct inspection states when frames are absent. Unsupported visual modes should still show readable metadata and an honest supported action.

## E04 — Live totals and “recent” history do not have reliable semantics (P0)

**Evidence:** core/dispatch.py:442–445 sorts requests and assignments by ID. server/host.py:225–230 then retains only the last 500 for the feed, without global stats. web/app.js:39–43 computes active and committed counts from those truncated lists when stats are absent. “Recent decisions” uses the last ten requests and their current statuses (:85–89), without event times.

**Confirmed source exercise:** A request `z-old` created at time 1 sorts after `a-new` created at time 2. Taking the lexical tail selects the older request. This affects arbitrary supplied IDs; default padded IDs can conceal it.

**Consequence:** The apparent committed total is a count within a slice, not the world total. Active assignments can be omitted when their IDs fall outside the slice. “Recent decisions” is neither chronological decision history nor guaranteed recent request history. Offline sampled frames do supply separate global stats (sim/world.py:430–441), making the semantics inconsistent across modes.

**Solve:** Return global counters independently of sampled entities; include all relevant active obligations and explicitly time-ordered terminal history. Carry visible/total counts and truncation information. Rename the current feed “Request statuses” until actual event history exists.

## E05 — Run changes can leave misleading state on screen (P0)

**Evidence:** web/app.js:116–124 leaves previous frames intact while fetching. On failed study selection, :177 only changes the small connection status; :184 keeps playing old frames. The dropdown remains on the newly requested run. details() clears rows and returns when a driver is absent (:16–22), leaving its former title/copy. loadReplay does not reset selection. Reconnect changes only a header (:197), retaining old map data.

**Consequence:** Users can mistake old evidence for the newly selected run, or read stale selection labels. This is a source-confirmed failure path, not a reproduced failed-network experiment.

**Solve:** Separate requested-run identity from loaded-run identity. Pause and mark loading; publish a new view atomically only after successful validation. On failure retain an explicitly labeled prior run or clear the view, restore the picker as appropriate, and offer Retry. Reset invalid entity selections and show snapshot age/stale status after disconnect.

## E06 — Playback animates samples; it does not debug events (P1)

**Evidence:** sim/world.py:635–645 caps snapshots at 120. web/app.js:182 steps one snapshot; :184 advances every 500ms and loops to zero regardless of elapsed scenario time. playing starts true (:3). There is no previous-event, failure jump, event search, breakpoint, speed or stop-at-outcome behavior.

**Observed:** A verified small simulation had 1,067 recorded events and 82 displayed frames. Playback works; pausing showed frame 18/82 at actor time 0:46. The frame cursor is not an event cursor.

**Consequence:** A short-lived hold or exact failing transition can occur between snapshots. A user cannot infer exact event timing or verification from the animation. Automatic looping can erase the apparent final outcome.

**Solve:** Keep snapshot playback clearly labeled and separate from exact trace navigation. Add next/previous event, jump to first failure, selected-request timeline, explicit time/speed and stop at the end. Respect reduced-motion preferences in JavaScript.

## E07 — The default demo does not showcase the richer simulator (P1)

**Evidence:** load.py:195–209 supplies small sinusoidal location motion; demo enables it at :492. Assignment completion is delayed by a timer (:163–165,186–193), rather than using simulator pickup/dropoff movement. core/dispatch.py:429–446 snapshots contain no `cells`, `journeys`, `multiplier` or global `stats`; server/host.py:225–230 does not add them. web/app.js:44–46 defaults price to 1 and cells to an empty list. The checkbox change handler is installed only for replay (:180).

**Consequence:** “H3 occupied cells” is visible in live mode but has no cells to display. The live demo's moving dots are artificial client movement, not the richer modeled journeys available offline. The product introduces itself through a weaker and different experience.

**Solve:** Lead with a recorded simulator scenario that demonstrates an actual dispatch story, then offer the socket runtime as advanced exploration. Make capabilities explicit per mode and hide or explain unsupported controls. Preserve the documented distinction between modeled movement and socket load.

## E08 — Artifacts lack a consistent user-facing identity (P1)

**Evidence:** cli.py:62,70,350–370 uses `artifacts/city.json` for both a legacy JSON file and, with `--bundle`, a directory. storage.py:10–24 replaces an existing JSON target. sim/runs.py:103–107 rejects existing bundle paths; studies.py:93–95 does the same for studies. Failure directories use UUID names (sim/artifacts.py:39).

**Consequence:** Repeating similar commands can overwrite evidence, fail, or create a directory named `.json`. Users manually track paths and artifact schemas. There is no run library or browser Open action.

**Solve:** Unique default run directories, titles, timestamps, clear artifact types and a recent-run library. Retain legacy import adapters; do not require users to understand schema numbers. Make replacement explicit and return View/Verify/Compare commands in concise CLI success output.

## E09 — Study results hide the tradeoffs they calculate (P1)

**Evidence:** web/app.js:154–166 renders pooled commitment fraction, counts and replicate count. studies.py:19–62,226–249 computes paired changes and comparison metadata. docs/RESEARCH.md:80–89 describes balked/unmatched outcomes, completion, conditional waiting/pickup, utilization, pairing and exploratory intervals. These do not appear in the comparison cards.

**Reproduced:** A tiny greedy fixed-price/surge study completed both arms and generated verified run directories and a report. It is functional evidence only, not policy-quality evidence.

**Consequence:** Users cannot judge whether a policy improves commitment at the cost of waiting, what happened to rejected/balked demand, or whether enough comparable runs exist. The backend carefully qualifies conclusions; the UI barely exposes the analysis.

**Solve:** A comparison table with a selected baseline, demand/accounting, commitment and completion, conditional wait/pickup, utilization, paired changes, coverage and uncertainty availability. Preserve all model/selection caveats. Link each cell to its contributing runs. Do not turn small synthetic studies into a leaderboard declaring a winner.

## E10 — Experiments have files but lack a usable job lifecycle (P2)

**Evidence:** CLI prints after research returns (cli.py:439–454). Each arm is a blocking supervised child (studies.py:176–195). One failed/timed-out arm stops the study (:211–215). Existing output directories are refused (:93–95); there is no resume entry point. Up to 80 arms and 600 seconds per arm are allowed (:79–92). Partial reports are preserved, which is valuable.

**Consequence:** Long work is hard to follow or recover. A retained partial report is not a visible resume/retry workflow. In-progress reports are not a live monitoring page; the viewer reads a report at startup (server/viewer.py:20–39).

**Solve:** Show queued/running/failed/complete state, current arm, progress, elapsed time, cancellation, retry failed arms and resume compatible completed work. Preserve partial outcomes and explain which comparisons remain valid.

## E11 — Interface accessibility fails during normal updates (P1)

**Evidence:** Each driver is focusable and has Enter/Space handlers (web/app.js:53–60), but all driver elements are replaced on every render (:50–62), including immediately upon selection (:58). Live updates arrive every 500ms (server/host.py:223); replay does likewise (web/app.js:184). Custom focus styles target buttons/inputs, not SVG drivers (web/style.css:2). Hundreds of driver tab stops precede playback controls in DOM order. Space does not prevent default scrolling.

**Reproduced:** Pressing Enter on `Inspect driver demo:d00000` selected that driver, then document.activeElement was BODY, with no active driver label.

**Solve:** Stable keyed nodes or a persistent list/table with preserved focus, keyboard shortcuts and a roving focus model for the map. Put essential controls before hundreds of entities in keyboard order. Provide an equivalent non-map investigation route.

**Responsive evidence:** Ordinary dots have diameter 8 in a 920-unit viewBox (app.js:53; index.html:39), only about 3px at a 360px-wide rendered map. There is no zoom/search/list alternative. At 850px and below the aside remains two columns even on a narrow phone (style.css:2). Phone overflow/target usability is inferred from source, not device-tested. The observed roughly 800px-wide browser showed a tall grid with a small central cluster and investigation details below it.

## E12 — Mode, error and limit communication is inconsistent (P2)

**Evidence:** host.py:335–342 constructs DurableShard, and Hello correctly carries persistence metadata (:247–255), but console startup always says “ephemeral; Ctrl-C ends the world” (:395). Browser ignores that persistence field and inherits the static ephemeral footer (web/index.html:63; app.js:191–195). Empty metrics initially show numeric zero (index.html:29–34). Errors use the same small, green connection status (app.js:177,202; style.css:2), without retry or a recovery action.

**Background failure:** CLI accepts any integer demo driver count (cli.py:86); validation happens inside the background producer (load.py:487–489). Host.spawn discards completed tasks without supervising producer failure (host.py:97–100), while run waits for the consumer (:398–406). Invalid fleet input or setup failure can leave the server listening without a functioning scenario. This failure path is source-confirmed; only parser acceptance was exercised.

**Limits:** max_requests defaults to 100,000 (core/model.py:10) and permanently rejects further new requests in that world (dispatch.py:154–162). Demo submits forever (load.py:495–500). There is no visible capacity budget, archive/new-world or retained-history lifecycle.

**Solve:** One run descriptor for runtime, recording, persistence, policy, capabilities, limits and health. Validate before exposing URLs; supervise producers. Distinguish not-loaded from zero, disconnected from healthy, inspectable from replay-compatible, and transient from recoverable errors. Explain the next supported action.

## E13 — Cluster mode is a separate headless workflow (P2)

**Evidence:** cluster/gateway.py:348–364 exposes only a WebSocket gateway and permits no browser Origin. There is no inspector HTTP listener or Subscribe/Snapshot workflow there. Durable mode supports greedy distance dispatch only (cluster/durable.py:19–21); it is not feature-equivalent to offline batch/road studies. The limitations are documented (docs/plans/phase-3-completion-audit.md:63–67).

**Consequence:** “One core, two runtimes” does not mean one integrated user workflow. Users need different clients and mental models to explore process recovery.

**Solve:** Mark cluster as advanced/headless now. Integrate a compatible aggregate inspection projection and fault/recovery timeline later if the chosen primary user needs them. Do not enlarge public deployment scope simply to make a nicer local research tool.

## E14 — Exact replay detects incompatibility but cannot locate its original environment (P2)

**Evidence:** sim/artifacts.py:128–146 checks execution/source hash and exact Python/H3, with additional solver checks when appropriate. provenance.py:39–46 records dependency versions and source/lock hashes, but not a source revision locator or an embedded environment recipe. Error text says “use the original checkout”.

**Consequence:** Someone receiving a bundle can identify incompatibility yet still lack the information required to restore compatibility.

**Solve:** Include a source revision/reference, dirty-source status and a reproducible dependency receipt. Show expected/actual mismatches and distinguish inspect-only support from exact re-execution. Source hashes alone identify bytes but do not retrieve them.

## E15 — Resource costs grow with retained history (P2, scope-dependent)

**Evidence:** Host constructs the full actor snapshot before trimming observer records (server/host.py:225–230). DurableShard hashes a full canonical snapshot every ingress (cluster/durable.py:47–77) and replays all history with digest verification during startup (:33–39). Outcomes remain retained for bounded runs.

**Consequence:** A small UI payload does not imply bounded backend projection or recovery work. Long-running use needs measurement and lifecycle management. No new throughput, startup-time or memory measurement was made in this audit.

**Solve:** Build bounded read projections, expose retained-state budgets, and measure representative sessions. Add checkpoint/compaction only with explicit recovery semantics if sustained operation becomes a requirement. Preserve canonical replay evidence. These are disclosed lab limitations, not grounds to demand a production distributed rewrite.

## Design evidence inventory

**Structure:** Eight authored interactive elements across all modes: brand link, study disclosure, study selector, cell checkbox, two transport buttons, seek slider and conditional attribution link (web/index.html:11,23,26,49–52,64). Dynamic driver buttons are additional (app.js:53–57). Normal live surface: 2 + D; simple replay: 5 + D; study replay: 7 + D; add attribution for roads. Deepest static tree is 9 elements including html, through html/body/main/workspace/map/svg/defs/pattern/path (index.html:2–41). No duplicate primary controls found. No JS imports; dead-prop count is inapplicable; full unused-code analysis not performed. The problem is missing useful actions, not excessive button count.

**Visual system:** Nine color tokens in style.css:1. Font sizes [10,11,12,14,18,19,26,28,32,40]px. Padding/margin/gaps [0,5,6,7,8,9,10,12,14,16,18,20,22,23,24,28,40,46]px plus 4vw gutters (style.css:2–4). The observed interface is visually coherent and restrained. Small 10–12px text carries important operational details. Calculated text-token contrast: ink/page 15.217:1, ink/panel 13.978:1, muted/page 7.052:1, muted/panel 6.478:1, accent/page 11.651:1, accent/panel 10.702:1. Primary text contrast is not the main defect.

**State coverage:** Empty and loading are partial; success status exists; errors are terse and have no recovery controls; native button/input focus exists but driver focus fails; no disabled/control-loading state. Missing-driver and failed-run-switch states are misleading. CSS reduced-motion handling changes scroll behavior only, while JS continues autoplay (style.css:2; app.js:184).

**Accessibility:** Semantic banner/main/aside, labeled statistics region and conditional study region exist (index.html:11–28,56). No skip link. Connection is role=status; decisions aria-live=off (:12,60). Native playback controls are keyboard reachable but follow all map driver tab stops. Map image semantics containing interactive descendants were not assistive-technology tested. Attribute presence alone is not proof of usability.

**Weight:** Raw JS 12,710 bytes, CSS 5,167, HTML 3,806. No frontend framework or external fonts. Source-derived initial requests excluding favicon/browser infrastructure: live 4 HTTP resources plus WS handshake; replay 5 HTTP resources; study 6. Initial transfer, render time and interactive latency were not measured. The 8-driver simulation artifact was about 892KiB including its full trace; viewer omits tape/demand/final_state (server/viewer.py:88–96). This is not evidence of a large frontend bundle.

**Copy inventory:** Branding/intro index.html:7,11,14–16; study labels :19–26 and app.js:154–166; metrics index.html:29–34; map/legend :38,46–49; selection :57–59 and app.js:21–27; transport :51–53; status/error app.js:119,124,147,177,192,197,202; footer index.html:63–65 and app.js:148–150. “Every decision”, “Recent decisions” and “Step” overstate the actual inspection semantics. “Actor time”, “H3 occupied cells”, “Follow an obligation”, “Location seq”, “hold”, raw arm labels and “replicates” need plain operational labels with technical detail available secondarily. Suggested labels: simulation time/authority clock; available-driver cells; driver details; location update; pending offer; next snapshot. No hidden-cost, scarcity or forced-continuity patterns found. README research/local-only/SLA caveats are unusually clear and should remain.

**CLI:** 25 top-level commands; sim has 18 non-help arguments, research 13, bench-multi 12 (cli.py:50–251; parser inventory). Flat help includes phase2-experiments and several parallel workflows. Group around Run, Inspect, Compare, Break, Data and advanced Operations, while retaining old entry points for compatibility.

## Runtime checks and limits of this audit

- Live demo: 60 drivers, working snapshots and driver details. Keyboard selection immediately lost focus to BODY. No browser console errors were observed during that inspection.
- Simulate → CLI replay: verified true, 1,067 events, 82 viewer frames. Browser playback and Pause worked.
- Bugs: both planted failures detected; expired-hold failure verified on replay; browser opening failed as documented above.
- Small paired study: 2/2 greedy fixed/surge arms complete. No policy quality conclusion drawn.
- No test suite, benchmark campaign, external dataset download, cluster crash/recovery experiment, full fresh install, screen reader session, phone-device run or real-user study performed.
- Existing .venv has a stale editable path to an old checkout. PYTHONPATH=src permitted local inspection. Do not generalize that workspace defect into a claim that documented fresh setup fails.
- Generated run data lives in /private/tmp; source remains unchanged. Audit artifacts live in this directory.
