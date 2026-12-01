# Hexfare product and workability audit — 2026-12-01

Scope: local repository /Users/hsv01/Hexfare; README onboarding; CLI; live browser inspector; simulator, successful runs, failure bundles, paired studies, and serving/cluster integration. Primary user inferred from the README: a developer investigating dispatch behavior and reproducing failures. Secondary user: an analyst comparing modeled policies. No user interviews or external competitor research.

Primary task: create or open a scenario, run it, find an interesting request, understand its decisions, preserve evidence, replay the execution, and compare a change.

Requested constraint: ignore test cases and assess user friendliness and workability. No test suite or coverage assessment is part of this audit. No implementation changes are authorized by this audit request. Product source remains unchanged; these files are audit artifacts.

Method: claude-mem:design-is design evidence gathering by three delegated auditors; root review of source, manual local CLI journeys and browser inspection. The audit includes functional integration findings beyond the visual design rubric. Scores are heuristic judgments, not measured user-study results. Runtime observations and source inferences are distinguished.

Live inspection: loopback demo at http://127.0.0.1:18788 (WebSocket 18787), 60 drivers. Local sandbox required permission for listening sockets; authorized loopback execution succeeded. The existing virtualenv has a stale editable install pointing at a former checkout, so commands were run with PYTHONPATH=src; this is a workspace condition, not evidence the published install is broken.

Constraints for recommendations: retain the deterministic dispatch core and evidence contracts; local-only research alpha; no requirement to become a public ride-hailing service. No deadline or visual reference supplied. Prioritize investigation workflows over new distributed features or cosmetic restyling.
