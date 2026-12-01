# End-to-end test plans

At baseline `c5fe018`, the regular suite has 7 API tests and 16 UI tests. Five UI tests fly real simulator drones. Each existing case below links to its test function and explains the assertion, the boundary it exercises and the cost or timing risk. The intentional failure canary runs separately.

| Domain | Existing API / UI | Next decision |
|---|---:|---|
| [Fleet registry and map](fleet.md) | 2 / 3 | Use controlled positions for the deferred trail journey. |
| [Commands](commands.md) | 5 / 3 | Add a real outage timeout and a late reply in separate changes. |
| [Alerts](alerts.md) | 0 / 4 | Distinguish single-row removal from the existing filtered removal. |
| [Missions](missions.md) | 0 / 3 | Reserve an additional flight for the active-mission outage criterion. |
| [Staff sessions](sessions.md) | 0 / 3 | Keep rotation and replay timing in service integration. |
| [Visitor sandboxes](visitors.md) | 0 / 0 | Add private visitor stack and lifecycle first, then isolation. |
| [Deployment and failure evidence](operations.md) | Opt-in canary | Evaluate deployed HTTP probes for PR 7. |

## Change and cost

When proposing or changing an E2E test, update its domain file in the same PR. Name the behavior, the lower-layer coverage, the observation that would fail on a broken deployment, and the cost of the chosen actor, drone and wait. Mark planned cases separately from tests that run. Use the framework’s [layer selection rules](../../../.claude/skills/choosing-tests/SKILL.md) and [E2E conventions](../../../.claude/skills/e2e-tests/SKILL.md).

[Issue #144](https://github.com/amiel349/skyhaul/issues/144) owns the command-during-outage test. [Issue #145](https://github.com/amiel349/skyhaul/issues/145) sequences visitor lifecycle (5a), visitor isolation (5b) and the delayed command reply (5c). Coordinate staff simulator helpers with #144. [Issue #19](https://github.com/amiel349/skyhaul/issues/19) tracks deferred cases; PR 7 selects those that need a deployed boundary.

On the [baseline CI run](https://github.com/amiel349/skyhaul/actions/runs/46742323958), the four-worker suite step took 37 seconds and stack startup took 74 seconds. Measure additions with repeated comparable runs, reporting startup, first-attempt suite time and retries separately. The additional 20 seconds for #144 is a target. For #145 the planning estimates are 20–60 seconds of local test time on warm stacks, 1–3 extra CI runner-minutes for the visitor job and 5–20 seconds in the staff suite. Parallel job durations can overlap. These estimates have not been benchmarked.
