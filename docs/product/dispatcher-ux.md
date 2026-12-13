# Dispatcher UX delivery plan

Proposed in #216. [ADR 0026](../adr/0026-dispatcher-context.md) describes the boundaries. The [approved console plan](ui-refactor-plan.md) and subsequent fixes, including #207, remain the baseline.

## Evidence and use

A Chromium walkthrough on `4cd61df` used a private five-drone simulation at 1440 × 900 in light mode. It covered trails, a dropped link, acknowledgement, a rejected Arm, takeoff, Go to, battery escalation and return, a two-stop mission through deletion, and a confirmed Simple mode redirect. Administrator Logs were empty. No Gemini, dark-theme or populated global log findings are inferred.

The reviewed comparisons below are the durable text version of the local visual audit. Numbers identify comparisons, not GitHub issues. The before column records observations. The after column proposes changes. The checks are future acceptance criteria. A second review compared the audit with the code and five original captures. It narrowed the scope of command blocking, incident grouping and deletion.

## Order of work

Start with #217, then #218 and #219. Keep each change independently releasable from main. The three fixes use current contracts and can proceed under their individual issues without adopting ADR 0026. The ADR remains proposed for owner review. The navigation work builds on #218 and command guidance should reuse the freshness rules from #219. Prioritize the remaining P1 rows before polish. P3 needs a new owner decision. Open focused follow-up issues as those rows are scheduled.

| Priority | Work | Comparisons | Starting points under `web/src` | Deliverable |
|---|---|---|---|---|
| P0 | Fleet identity #217 | 7 | `components/FleetList.vue` | Keep names distinguishable at 200 and 260 px. Give state, ETA and severity room to wrap without covering identity. |
| P0 | Mission ownership #218 | 3 | `stores/selection.ts`, `stores/missions.ts` | Open the owner and route together. Invalidate stale requests on selection change. |
| P0 | Battery response #219 | 2 | `components/useAlertGoHome.ts` | Use the same per-aircraft pending and recovery state on both alert surfaces. Keep event rows independent. |
| P1 | Fault feedback | 6 | `components/BreakSomething.vue` | Clear obsolete promises when consumed or expired. Do not infer an exact end from missing timestamps. |
| P1 | Command guidance | 1, 4, 5, 13 | `commands/availability.ts`, `components/CommandForm.vue` | Warn on possible conflicts, keep deliberate actions reachable and preserve a rejected draft on its original aircraft. |
| P1 | Tray priority and size | 8, 9 | `components/AlertList.vue`, `views/FleetView.vue` | Name the most urgent visible warning. Recover unused space without breaking resize, error or critical states. |
| P1 | Map continuity | 10, 11, 18 | `views/FleetView.vue`, `views/MissionsView.vue` | Restore scoped selection and map state. Distinguish dismiss from shared deletion. |
| P1 | Operator vocabulary | 22, 23, 24, 29 | `commands/outcome.ts`, `components/MissionDetail.vue` | Use readable labels. Distinguish request, acknowledgement and observed state. |
| P1 | Copilot review | 14, 15, 16 | `components/ChatPanel.vue` | Keep step order, confirmation, consent, partial outcomes and scope visible. |
| P2 | Completed onboarding | 19 | `components/TryThis.vue` | Retain the header entry until completion and expose replay. |
| P2 | Map layer feedback | 21 | `components/FleetMap.vue` | Expose the active trail mode with keyboard and pointer. |
| P2 | Inspector and table polish | 25, 26, 27, 30, 28 | `components/MissionPlanner.vue`, `views/LogsView.vue` | Improve state labels, fields and empty views. Validate populated logs separately. |
| P3 | Dedicated planning mode | 12 | `components/MissionPlanner.vue` | Decide draft lifecycle and narrow-screen navigation before replacing the planner. |
| P3 | Route decluttering | 20 | `components/FleetMap.vue` | Prototype zoom thresholds and verify dense routes before rollout. |
| P3 | Simple mode telemetry | 17 | `components/ChatPanel.vue` | Requires product and copilot review under ADR 0022 before expanding the parser. |

## Delivery checks

- Prove stale events, eligibility and selection races in store or pure unit tests. Exercise sizes, blocked reasons, focus, labels and action results with real browser component tests. Reuse the existing command and mission journeys for cross-service outcomes.
- Check light and dark at 390, 1100 and 1440 px, plus the 200 px splitter minimum and 260 px default rail (`SIDE_MIN` and `DEFAULTS.fleet` in [useResizable.ts](../../web/src/layout/useResizable.ts)). Include keyboard, touch, readable contrast, zoom and long labels. Check loading, empty, denied, failure, reconnect and simulation restart. Preserve shared components, stable test IDs and the existing role matrix.
- Replay the busy shift with two aircraft. Inspect a mission, switch aircraft, lose a link, open Alerts and return, trigger both battery levels, then confirm return. Verify the selected route, visible warning, separate acknowledgements and one response state. Verify no draft crosses accounts.
- Run the web gates and repository checks for implementation PRs. Revert the affected PR if selection, command availability or visibility of critical events regresses. These stages require no data migration.

## Before and after by work item

### Fleet identity

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 7 | All five aircraft appeared as “Sandbox dro…” while their ETAs occupied the first line. The distinguishing number disappeared. | Give names their own space. Allow long names to wrap so their distinguishing suffix remains visible. Keep original names, full IDs for assistive technology and search behavior. | All five IDs remain distinguishable at the original sidebar width, including with long ETAs. Check both 200 and 260 px widths. |

### Mission ownership

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 3 | I selected Drone 5, but Missions reopened Drone 3’s aborted patrol. Its twelve waypoint labels stayed on the map. | Select the owner when opening a mission. Close mismatched details and remove the old overlay when changing drones. Discard superseded responses. | Select 05 after inspecting 03. All default surfaces show 05 and no route for 03 remains. |

### Battery response

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 2 | At 9% the aircraft was returning. Both the low and critical alerts still offered Go home, even after acceptance. | Retain each event and its actions. Share pending state by aircraft and disable redundant returns with a reason when fresh telemetry confirms Returning. Keep acceptance distinct from motion. Defer incident grouping. | Both alert surfaces explain the disabled action while returning. Failed attempts allow retry when eligible. Acknowledgement and removal stay separate. |

### Fault feedback

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 6 | After Arm was rejected, the demo promised the next command would fail. My retry succeeded while that promise remained visible. | Clear stale promises on confirmed consumption or known expiry. With no reliable expiry or correlation, report the injection as a past event. Keep raw details available. | The next successful Arm has no pending-rejection message. Expired timed faults stop showing as active. |

### Command guidance

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 1 | I picked a destination and altitude before the drone refused Go to with MISSION_ACTIVE. The active patrol was already known. | Mission status can lag or stick. Warn from available mission evidence without blocking Go to. Offer a separate abort review and require a fresh explicit send for any redirect. | Stale mission data never locks out Go to. Rejection keeps the original target for the same drone. No automatic abort or retry. |
| 4 | After landing, every visible shortcut was unavailable. Arm lived under More commands, below a destination form still showing validation errors. | Derive available actions from current telemetry and permissions. Retire obsolete forms and show the previous outcome once. Label each submit button with its action. Combine Send and the command name in a single label. | With fresh telemetry, lead with Arm on the ground and Take off when armed. Show Go to, Return home and Land in flight, with mission context on patrol. Explain fresh-state restrictions. Lost links never block on stale values. |
| 5 | A useful link-loss banner sat above a green battery estimate and Send Arm while the last report said Flying. The global indicator still said Live. | Label last-known readings and suppress live predictions. Order shortcuts by the last report. Keep commands available with a delivery warning while data is uncertain. | A flying aircraft losing contact never defaults to Arm. Fresh telemetry restores live estimates. |
| 13 | Go to opened empty latitude and longitude fields. Picking a point on the map required an extra control halfway down the form. | Enter pick mode immediately for an eligible drone. Let the operator select a point, review altitude and send. Preserve numeric entry as an alternate path and keep speed optional. | The first map click after Go to sets a visible target. No command sends until the operator confirms the destination. |

### Tray priority and size

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 8 | At 13% battery, “2 open” gave the same weight to a deteriorating battery and a restored link. I had to expand the drawer to learn what mattered. | Add the most urgent warning to the existing summary. Preserve capped counts, operator folding and automatic opening for new unacknowledged critical alerts. | An operator tracking another mission can identify the affected drone and condition without opening the drawer. |
| 9 | The open drawer left the selected aircraft against the bottom edge. Even the empty state reserved a large blank region. | Aim for the original 36 px empty and folded summary when content fits. Preserve the draggable divider and saved split from PR #207. Respect longer warnings, loading and error states. | Check empty and folded trays. On expansion keep the selected aircraft, label and route clear of attribution. Verify keyboard resizing and saved splits. |

### Map continuity

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 10 | After Alerts → Map, the Lost filter survived but the selected inspector was empty. I had to select the same drone again. | Preserve selection, zoom, position, filters, inspector tab and safe drafts per aircraft. Add direct map links from tables and alerts. Revalidate restored drafts before sending. | A round trip restores the same aircraft without extra clicks. A direct link to another drone overrides the previous selection. |
| 11 | The full page offered filters, row menus and unusable selection boxes. Clicking a title did not open its details. Creation lived on Map. | Link titles to details and New mission to map planning. Keep selection eligibility visible and explain why live missions cannot be deleted. | A dispatcher can start planning or track a live mission in one click from this page. |
| 18 | Deleting Harbor run warned that everyone would lose access to its history. Simply clearing a finished route needs a distinct action. | Dismiss only the local inspection. Preserve confirmed soft deletion of planned and finished missions under ADR 0023. Dispatching and active missions cannot be deleted. No archive operation. | Dismiss preserves everyone’s history. Live missions cannot be deleted. |

### Operator vocabulary

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 22 | The map used LOW_BATTERY. The table showed Low battery followed by “battery low.” Repeated words supplied no new information. | Use the same readable title in the drawer, table and notifications. Put a measurement or recovery detail on the second line and reserve event codes for diagnostics. | A single event has one title across all surfaces. Its supporting line adds a fact. |
| 23 | The alert button said Go home while its receipt said Return home. Other screens used RETURN_HOME, Go to and GOTO. | Use one operator vocabulary. Preserve the approved Go home action on both alert surfaces pending any naming decision. Keep diagnostic command identifiers in details. | For each command the visible receipt clearly identifies the action. Both alert surfaces agree. |
| 24 | Acked, Nacked and Refused: INJECTED force the operator to interpret protocol states. Ordinary rejection uses the same attention color as an emergency. | Use Accepted, Rejected and No response with the reason. Reserve critical emphasis for active hazards and distinguish a missing reply from an explicit refusal. | Operators can distinguish all three outcomes without decoding abbreviations. Technical receipts remain accessible. |
| 29 | Created: DISPATCHING and Command: START_MISSION read like backend events. They also make distinguishing requests from actual state changes harder. | Use plain-language verbs that preserve whether an event was requested, acknowledged or observed. Reveal original values and exact timestamps in details. | A sent request never appears as a completed action before confirmation. |

### Copilot review

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 14 | The proposal repeated the aircraft name and action metadata for every step. The generic Confirm button gave no hint it would end a patrol. | Lead with the outcome, show the consequence once, number the dependent steps and provide an explicit cancel action. Keep operator approval mandatory. | Before confirmation the destination, aircraft, altitude and interrupted mission are visible. Cancel sends nothing. |
| 15 | After confirmation the card still asked me to review and confirm. Two acceptance badges, raw acknowledgements and a summary repeated the result. | Replace review text with current execution status. Keep receipts in details. Show partial failures inline with the last successful step, and reserve arrival language for verified arrival. | Acceptance never implies arrival. If step two fails, the first step’s effect and remaining action stay explicit. |
| 16 | “Ask about your fleet” invited a battery question. Simple mode answered with an example flight command instead of a way to inspect battery. | Tailor the placeholder and examples to available capabilities. Recover unsupported questions with links to the relevant inspector rather than unrelated flight suggestions. | An unsupported information request leads to information or an inspection shortcut without generating a flight proposal. |

### Completed onboarding

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 19 | Live, Try this 4/4, Ask SkyhaulAI, Simulation and Demo competed across the header. Completed onboarding stayed prominent. | Retain the header pill through onboarding. Hide it after 4/4 and offer replay from Simulation. Keep the shared header and contextual fault shortcut. | After completing onboarding the checklist leaves the top bar. The demo context and selected-aircraft fault tools remain obvious. |

### Map layer feedback

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 21 | The trail selector lives in Layers. Closing the menu removes the visible name of the active mode. | Mark the layers control when trails are active and expose the mode on hover, focus or tap. Keep the home overlay separate. | All, selected and off are distinguishable without reopening the menu or relying on color. |

### Inspector and table polish

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 25 | The same green treatment was used for active and completed work while Flying was neutral. Scanning a mixed list takes extra reading. Completed wrapped under some names while Active stayed beside others. | Use teal for activity, muted green for successful completion, amber for attention and red for critical conditions. Pair color with words and distinct symbols. Align state chips in one consistent slot across mission rows, including long titles. | Validate chip alignment, tray and battery contrast in light and dark before settling colors. Captures cover light only. |
| 26 | The inspector repeated Missions in the tab, heading and back link, leaving less space for the actual mission name. | Use a single back link and a prominent mission title. Keep ownership, progress and state visible without another section header. | The inspector shows one local Missions label and an unambiguous route title. |
| 27 | Three small numeric boxes per stop lost their visible field identities when populated. Only altitude had a unit alongside it. | Expand only the stop being edited. Keep units and labels visible next to exact values while other rows stay compact. Use the shared disabled treatment and keep both save reasons accessible. | A populated waypoint remains understandable without relying on placeholder text or field order. |
| 30 | The isolated administrator views said No commands or No mission events. They gave no clue whether the workspace was empty or filtering hid results. | Name the current scope. Distinguish a fresh workspace from filtered results and offer a relevant recovery action. Populated global logs still need separate evaluation. | An empty workspace explains what will populate it. Zero filtered matches expose Clear filters. |
| 28 | The critical label and percentage wrapped onto separate lines. Changing flight state squeezed the drone name and shifted battery values. | Allow enough space for severity and percentage. Align the inspector bar and percentage with the label. Give low readings a contrasting boundary while keeping the fill proportional. Keep zero empty. | Verify 100%, 13%, 9% and 0% in both themes with no collisions or misleading fill. Verify the inspector percentage and bar share a line. |

### Dedicated planning mode

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 12 | The planner, coordinates, filters and unrelated mission history occupied the same narrow column while I created Harbor run. | Use a dedicated planning mode. Show the selected aircraft, editable name and route. Keep the footer visible as stops accumulate. Return to browsing when planning ends. | Adding a long route never pushes the primary action out of reach or exposes unrelated history. |

### Route decluttering

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 20 | Twelve labels overlapped at fleet zoom and covered the selected drone. Nearby trails had similar visual weight. | Show a route outline at fleet scale. Fit the selected route, prioritize the aircraft, next stop and destination, and reveal all numbers only when they fit. Subdue unrelated trails. | A 12-stop route never obscures the aircraft. Zooming in reveals individual stops, with completed segments visually distinct. |

### Simple mode telemetry

| Audit | Before | Proposed change | Acceptance check |
|---|---|---|---|
| 17 | Simple mode could not answer the battery question even though the fleet already had the reading. | Resolve basic battery, position and flight-state queries from authorized fleet data. Show freshness and distinguish last-known readings. The example values illustrate the proposed response. | A supported telemetry question works without a model call. Missing, ambiguous or stale data is identified explicitly. |

## Workspace synthesis

Comparison 31 combines the earlier changes in the existing three columns. Today a warning can disappear behind a count while the inspector shows unrelated work. Keep aircraft identity on the left, geographic context in the middle and the selected task on the right. The visible alert summary must identify the urgent aircraft without changing the selection. This adds no separate implementation task.
