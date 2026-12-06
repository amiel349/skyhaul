# End-to-end test plans

The regular suite has 13 API tests and 31 UI tests (44 in all). Two API tests and sixteen UI tests carry the real-simulator marker (the new mission lifecycle class carries it for its two flying tests). Each existing case below names the test and links to its source file and explains the assertion, the boundary it exercises and the cost or timing risk. The intentional failure canary runs separately.

| Domain | Existing API / UI | Next decision |
|---|---:|---|
| [Fleet registry and map](fleet.md) | 2 / 3 | Trail growth and preferences stay in web tests. |
| [Commands](commands.md) | 6 / 3 | Late replies and map picking are covered. |
| [Alerts](alerts.md) | 0 / 4 | Single removal is covered. The first acknowledgement audit is checked in integration. |
| [Missions](missions.md) | 0 / 6 | Active-mission link loss is checked in mission integration. |
| [Console pages](console-pages.md) | 0 / 4 | Table behaviour, filters and the 429 stop stay in component tests. |
| [Staff sessions](sessions.md) | 0 / 3 | Keep rotation and replay timing in service integration. |
| [Visitor sandboxes](visitors.md) | 0 / 7 | Nothing planned; idle expiry and the concurrency races stay in integration. |
| [Copilot chat](copilot.md) | 1 / 1 | Eval cases and confirmation failures stay at lower layers. |
| [Deployment and failure evidence](operations.md) | 4 / 0, plus the opt-in canary | Four API probes cover the deployed HTTP edge. |

## Change and cost

When proposing or changing an E2E test, update its domain file in the same PR. Name the behavior, the lower-layer coverage, the observation that would fail on a broken deployment, and the cost of the chosen actor, drone and wait. Mark planned cases separately from tests that run. Use the framework’s [layer selection rules](../../../.claude/skills/choosing-tests/SKILL.md) and [E2E conventions](../../../.claude/skills/e2e-tests/SKILL.md).

The command-during-outage test shipped in [PR #147](https://github.com/amiel349/skyhaul/pull/147), closing #144. [Issue #145](https://github.com/amiel349/skyhaul/issues/145) sequences visitor lifecycle (5a, shipped with sandboxes on in the one E2E stack), visitor isolation (5b, shipped in the same stack) and the delayed command reply (5c, dropped). [Issue #19](https://github.com/amiel349/skyhaul/issues/19) tracks deferred cases; PR 7 took those that need a deployed boundary.

On the [baseline CI run](https://github.com/amiel349/skyhaul/actions/runs/46742323958), the four-worker suite step took 37 seconds and stack startup took 74 seconds. Measure additions with repeated comparable runs, reporting startup, first-attempt suite time and retries separately. PR #147 reported roughly one second of added local suite time on four workers (25.0–28.3 s before and 25.9–28.5 s after, three runs each). PR 5a (#148) runs in the one E2E stack and job, with no second stack start: on CI, six runs of the four-worker suite took 31.1 to 34.3 s with the four visitor tests included (28 tests in all). Visitor isolation (5b) adds three more visitor tests (31 in all) to the same job. The three HTTP probes of PR 7 make 34; locally on four workers the suite took 32.8 s before and 34.7 to 35.4 s after, one run each, not yet measured on CI. Locally, the whole suite took 34 s on four workers with one retry allowed and no retry used; measure it on CI the same way as before.

## PR 7 merge order and budget

1. Merge this plan after #150 (already on main). No other PR was open at review. The shared edit points are this inventory and the domain notes.
2. One implementation PR for the three [HTTP probes](operations.md), their narrow client and transport support, and inventory updates. Add exactly one source link per implemented test and update the API count from 8 to 11. No new UI objects, stacks, workers or serial groups.
3. The two service integration assertions in [missions](missions.md) and [alerts](alerts.md) share the mission integration module. They shipped in the same pull request as the probes and stay outside the E2E time budget.

On main at `c763f39`, E2E main took 2m33s, including 68s for stack startup and 42s for the suite on four workers. Budget an estimated 1–3s extra suite time locally on a warm stack and in CI. Three requests have no flight or browser wait. Verify with three comparable E2E job runs on CI after implementation. Report step duration, startup and retries separately and investigate a suite step above about 60s or any fail-then-pass. Quarantine removal remains a human decision. [Baseline run](https://github.com/amiel349/skyhaul/actions/runs/46860944450) · [Deferred items and layer decisions](https://github.com/amiel349/skyhaul/issues/19)
