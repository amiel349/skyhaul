# Console UI refactor (v2)

Status on 2026-12-08: **plan approved by the owner**, including the six decisions below. Nothing is built.

Visual plan, with before/after mockups of every screen and key state in both themes: [Skyhaul console UI refactor v2](https://claude.ai/artifact/RMTgWcroWwxEhSVsX5QpG8) (canvas artifact; ask the owner for access). This document is the text version of that canvas. If the two disagree, this document wins.

Replaces the closed plan in #185.

## Goal and done when

In command and control the operator must see what matters at a glance. Lower-importance data goes to tooltips, popovers or a collapsed section. Rare and destructive actions show on hover or focus and stay reachable by keyboard and touch. Empty panels fold, and duplicated messages and dev hints go. The look is calmer and more consistent: smaller, lighter buttons, fewer boxes, one status-chip style, relative times.

Done when the nine UI PRs below are merged, every case in the inventory is handled, and `make check` enforces the mechanical rules (see "Keeping the line").

## How this was found

- Read every view, component and store in `web/src` (6 pages, 38 components) and the four roles in `auth/permissions.ts`.
- Ran the local stack as a demo visitor at 1440, 1100 and 390 px, dark and light, and caused link loss, battery drain and a NACK with Break something. The Logs page is admin only and was reviewed from the code.
- Checked contrast for every text and boundary token on its real surface in both themes.

## Owner decisions (2026-12-08)

1. **One header on every page.** The simulation menu and Ask SkyhaulAI show on all five pages (today the chip is on Map and Fleet only, the chat on Map only). Pick on map in the chat works only on the Map page.
2. **Go home on the Alerts page** for open battery alerts, the same action and rules as the Map alert tray.
3. **Exact-time tooltips show UTC and local time.** Cells show relative time.
4. **Status words in sentence case** ("Flying", "Link lost") instead of enums. The enum stays in the tooltip and in `data-tone`. E2E locators that read chip text change with the chip PR.
5. **Acknowledge keeps the alert.** It dims it and moves it below the unacknowledged ones; Remove stays a separate action. This settles the open question from 2026-11-29.
6. **"Try this" becomes a header pill** ("Try this 1/4") with a popover, instead of a full-width bar.

## Principles

| Tier | What goes there |
|---|---|
| Always visible | Drone name, flight state, link when it is not UP, battery with minutes left, open alerts by severity, the one next action, a blocked reason at the moment of action, errors, the result of the action just taken. |
| Hover, focus or tap | IDs, exact times, coordinates, payloads, Delete and Remove (in a ⋯ menu), secondary row actions. The ⋯ button is always visible on touch screens (`pointer: coarse`) and on the focused or selected row. |
| Collapsed | Empty panels fold to one line. Rarely changed filters sit behind one button with a count. Demo tools (Break something) and drone details fold. |
| Removed | Repeated messages (one message per fact), dev hints, permanent helper text, "UP" chips on healthy drones, actions with nothing to act on. |

## Visual language

- **Buttons:** four variants. Primary is solid accent, one per area, for the next action. Secondary is an outline in `--control-line` with a transparent fill. Ghost is text only with a hover tint. Danger is red text in lists; solid red only on the final confirm in a dialog. Sizes `sm` 28 px and `md` 32 px, radius 6 px; on `pointer: coarse` the hit area is 44 px. Icon buttons are 28 px squares with an `aria-label` and a tooltip.
- **Status chips:** a word, a dot and a 10% tint of the tone. Sentence case in Plex Sans. Never colour alone: Link lost keeps a dashed outline, Low and Critical battery keep the hatched bar.
- **Time:** one `RelTime` component. "just now" under 10 s, "12 s ago", "4 min ago", clock time later the same day, "8 Dec 14:05" for older times. The exact time (UTC and local) shows in a tooltip on hover, focus and tap, and is read by screen readers. Ages tick on `serverNow()`. The Logs page keeps an "Exact time" switch.
- **Type:** 20/600 page title, 16/600 panel title, 14 body, 13 dense rows and controls, 12 meta. Sentence-case labels; capitals only in table headers. Plex Mono only for IDs, coordinates, exact times and numbers in tables.
- **Spacing and radius:** 4, 8, 12, 16, 24 px. Radius 4 px for chips, 6 px for controls, 10 px for panels. Rows are 36 px (dense tables 32 px). One panel per column, with sections separated by space rather than more borders.
- **Empty states:** an icon and one line, plus the action that fixes it where there is one (for example New simulation).
- **Icons:** one hand-written inline SVG set (stroke, `currentColor`, 16 and 20 px). No icon package, so ADR 0017 holds.
- **Ask SkyhaulAI:** a four-point spark with a small companion spark, on the accent-soft tint, with the label "Ask SkyhaulAI". Under 1100 px it shows the icon only, with the same accessible name, a tooltip and a 44 px touch target.

### Token changes (WCAG AA, both themes)

| Token | Dark | Light | Use | Contrast (dark · light) |
|---|---|---|---|---|
| `--control-line` (new) | `#66778c` | `#748193` | Borders of inputs, selects, checkboxes, outline buttons | 3.78 on panel, 3.51 on panel-2, 3.04 on accent-soft · 3.96 on panel, 3.65 on panel-2, 3.36 on accent-soft (needs 3:1; accent-soft is the selected-row surface). Today `--line` gives 1.30 · 1.37. |
| `--line` | `#243040` | `#d6dde6` | Decorative dividers only (unchanged) | not a control boundary any more |
| `--tint-ok/warn/crit/accent` (new) | `color-mix(in srgb, var(--x) 10%, var(--panel))` | same | Chip and banner backgrounds | Text on tint: ok 6.57 · 4.67, warn 6.81 · 5.01, crit 5.04 · 4.90, accent 6.16 · 5.24 |
| `--hover` (new) | `color-mix(in srgb, var(--ink) 6%, var(--panel))` | same | Row and ghost-button hover | ink on it at least 12:1 |
| `--radius-*`, `--space-*`, `--text-*` (new) | 4/6/10 px · 4/8/12/16/24 px · 12/13/14/16/20 px | same | Shared geometry | — |
| `--muted`, `--accent`, `--ok`, `--warn`, `--crit` | unchanged | unchanged | Text | muted 5.98 · 5.43, accent 7.22 · 6.07, crit 5.71 · 5.69 on panel |

The focus ring stays 2 px `--focus`. Every disabled action also says why, in a tooltip or inline at the point of action. A disabled button that has a reason uses `aria-disabled="true"` (focusable, click ignored) instead of native `disabled`, so keyboard users reach the tooltip.

## Keeping the line (future features)

The repo is the single source of truth: tokens in `global.css`, the shared parts in `web/src/components`, and the rules in a skill. The canvas artifact is a reference only. These land in UI-1.

1. **Shared parts are the only way to draw the common things.** `AppButton`, `IconButton`, `AppIcon`, `StatusChip`, `RelTime`, `RowMenu`, `AppTooltip`, `EmptyState`, `Disclosure` and `MapPickBar`. A feature composes them; it does not style its own buttons, chips or times.
2. **Skill `.claude/skills/ui-design/`:** the tiers, the visual language and the token table above, written as short rules with do and don't examples. CLAUDE.md gets one line under "Key design rules" pointing to it. The `pr-review` skill's frontend checklist checks UI changes against it, so `/claude-review` and the reviewer session catch drift.
3. **Machine checks in `make check`:**
   - Stylelint: no colour literals outside `global.css`, and radius and font size only from tokens. This enforces ADR 0017's "no component hard-codes a colour".
   - `axe` checks in component tests: contrast, names and roles. This is the automated contrast scan deferred to #19.
   - A small check in `pnpm check:tests` that flags `formatTimestamp(` in a template outside `RelTime` and the Logs exact mode.
4. **Process for a feature with UI:**
   - The product issue gets a "UI" section: what is always visible, what goes on hover, and the empty, loading and error states.
   - A feature that needs a pattern the skill does not cover gets a mockup artifact first. Once the owner approves it, the pattern is added to the skill and the shared parts in the same PR as the feature.
5. **No new tool for now.** A component gallery (Storybook or Histoire) and screenshot tests are the usual next steps. They are heavy for this size of app, and the live map makes screenshot tests flaky. Revisit them if the component count grows a lot.

## Case inventory (74 cases)

Roles: admin (everything, Logs), dispatcher (commands, missions, acknowledge, remove), viewer (read only), visitor (own sandbox). Admin and visitor have the simulation menu.

| # | Where | Case | What is wrong | Why it matters | Change | Kind | PR |
|---|---|---|---|---|---|---|---|
| 1 | Header | All roles, every page | Brand, 5 links, connection, chat, simulation chip (title + state + count + 2 buttons), identity text and avatar in one row; wraps at 1100px. | The eye has no anchor; on a laptop the bar takes two rows of map. | One 52px row: brand · nav · spacer · connection dot · Simulation ▾ · Ask SkyhaulAI · avatar. Identity text goes into the avatar menu. | Redesigned, Removed | UI-2 |
| 2 | Header | Pages differ | Simulation chip only on Map and Fleet; chat only on Map. Missions, Alerts, Logs have neither. | An admin on Alerts cannot see that the simulation stopped. | Same header on every page (decision 1). | Redesigned | UI-2 |
| 3 | Header | Connection live / reconnecting / offline | “live” in small grey text; Reconnecting shows twice (badge + dashed box). | Healthy should be quiet, a broken feed loud. | Dot + “Live” quiet; “Reconnecting…” warn chip once; “Offline, data may be stale” crit chip with the age of the last update. | Always visible, Redesigned | UI-2 |
| 4 | Header | Simulation: none / starting / running / stopping / stopped / failed | Chip with title, state chip, count, New simulation, Stop: five items always. | Crowding; Stop sits next to New and is easy to hit. | One menu button “Simulation · Running · 5” with a state dot. Menu: drones, idle expiry, New simulation, Stop (confirm). Starting/stopping show a spinner in the button. | Collapsed, Redesigned | UI-2 |
| 5 | Header | Idle expiry < 2 min (visitor, admin) | Full-width banner card with three paragraphs. | Right to be loud, but too tall. | One-line warn bar under the header: “Stops in 1:42 for inactivity · Keep going”. | Always visible, Redesigned | UI-2 |
| 6 | Header | Viewer and dispatcher | Avatar menu fine; identity text crowds bar. | — | Avatar menu shows email, role chip, theme, sign out. | Tooltip | UI-2 |
| 7 | Header | Visitor | Shows “Demo visitor / Visitor” twice-ish; “Staff sign in” only inside the menu. | Fine for visitors; text is noise. | Avatar menu keeps Staff sign in. Bar shows “Demo” chip only. | Removed | UI-2 |
| 8 | Header | Narrow (< 1000px) and phone | Everything wraps into 4 rows; avatar alone on its own line. | On a phone the map starts below the fold. | Nav collapses into a ☰ menu; chat and simulation become icon buttons; one row. | Redesigned | UI-2 |
| 9 | Header | Try this checklist (visitor/admin with own running sim) | Full-width bar with 4 checkboxes and a Next hint under the header. | Costs ~60px of map for onboarding; checkboxes look clickable but are not. | “Try this 1/4” pill in the header; popover with the steps and Next hint (decision 6). | Collapsed | UI-2 |
| 10 | Map · fleet rail | No telemetry yet | Each card: NO DATA chip, “No data” state, empty bar + “No data”, plus the id under the name. | Three warnings per drone hide the one fact: waiting for data. | One muted line “Waiting for telemetry”, no chip, no bar. | Removed, Redesigned | UI-3 |
| 11 | Map · fleet rail | Every card | Id shown under the name; name often contains the number already. | Doubles row height; ids are for lookup, not scanning. | Id in tooltip, in search and in the inspector details. Rows 44px. | Tooltip | UI-3 |
| 12 | Map · fleet rail | Link UP | Green UP chip on every healthy drone. | Noise on 95% of rows. | No chip when UP. LOST keeps a dashed red “Link lost” chip. | Removed | UI-3 |
| 13 | Map · fleet rail | Link lost | Chip LOST plus battery “No data” (battery blanked while lost). | Losing the last known battery hides the most urgent fact. | Show last battery, dimmed, with “as of 2 min ago” in the tooltip. | Always visible, Fix/new | UI-3 |
| 14 | Map · fleet rail | Low / critical battery | Text LOW 18% in orange inside bar row. | Good, keep. | Battery chip “Low 18%” / “Critical 7%” with the hatched bar; list order stays stable. | Always visible | UI-3 |
| 15 | Map · fleet rail | Filter | Link filter select truncated to “All li…” and shows two chevrons (the wrapper gets AppSelect's .select style). | Looks broken. | Segmented “All · Lost” toggle under search (UP needs no filter); fix the class clash. | Redesigned, Fix/new | UI-3 |
| 16 | Map · fleet rail | Many drones, long names | Names wrap to several lines; list scrolls with the page on narrow screens. | Scanning 50 drones is slow. | One-line names with ellipsis + tooltip; count “50” in the title; search stays sticky. | Tooltip | UI-3 |
| 17 | Map · map | No live data (dev build) | “Start the simulator: make sim, then make seed” on the map. | Dev hint in product UI. | Removed. Empty fleet shows one empty state in the rail. | Removed | UI-3 |
| 18 | Map · map | Panel title and controls | “LIVE MAP” heading row with trails select and Show all homes. | 40px of chrome above the map. | No title row. A Layers icon button on the map opens trails and homes. | Collapsed | UI-3 |
| 19 | Map · map | Drone labels | Every drone has a permanent label; labels overlap and cover each other. | Unreadable at 5+ drones. | Labels only for the selected, hovered, lost and low-battery drones; others on hover. | Hover/focus | UI-3 |
| 20 | Map · map | Pick modes (GOTO, route, new-sim placement, SkyhaulAI map pick) | Four banner variants, each with its own words and buttons. | Fine, but they should share one pattern. | One floating pick bar: what you are picking · count · Use map centre · Done/Cancel. Used by M5c Pick on map too. | Redesigned | UI-3 |
| 21 | Map · alerts tray | Empty | Panel with three filters, “Remove 0 filtered alerts” and “No alerts” takes a third of the column. | Wastes the map; offers an action with nothing to act on. | Folds to a 36px bar “No open alerts”, no splitter. | Collapsed, Removed | UI-3 |
| 22 | Map · alerts tray | Loading / error | Loading shows “No alerts” (store has no loaded flag). | Says “all clear” before it knows. | Store gets loaded/stale state. Loading: “Loading alerts…”. Error: crit bar with Retry. | Fix/new | UI-3 |
| 23 | Map · alerts tray | Open alerts | Count + “1 unread”, three filter selects, Remove filtered button on the tray. | The operator needs the newest critical first, not filters. | Bar shows “3 open · 1 critical”, expands to the newest rows; counts “200+” when more pages exist. Filters and Remove filtered live on the Alerts page. | Redesigned, Collapsed | UI-3 |
| 24 | Map · alerts tray | New critical arrives while folded | Nothing changes in a folded state (there is none yet). | A critical must not hide. | Tray opens itself for a new unacknowledged critical, polite announcement, no focus move. | Fix/new | UI-3 |
| 25 | Map · alerts tray | Battery alert (dispatcher, admin, visitor) | Go home button, reason and result shown. | Must stay. | Go home stays visible on the row, with blocked reason inline and ACK/NACK/timeout result. | Always visible | UI-3 |
| 26 | Map · alerts tray | Row actions | Acknowledge + red Remove on every row, full UTC time. | Remove is rare and destructive. | Acknowledge visible on unacked rows; Remove in ⋯ menu; time relative. | Hover/focus, Tooltip | UI-3 |
| 27 | Map · alerts tray | Viewer | No ack/remove (correct). | — | Rows read-only, no ⋯ menu. | Always visible | UI-3 |
| 28 | Map · inspector | Switch Drone view / Missions | Two buttons, the active one solid primary. | Looks like two actions. | Segmented control “Drone · Missions”. | Redesigned | UI-3 |
| 29 | Map · inspector | No drone selected | “Select a drone” card + “Command log / No commands yet” card. | Two empty cards. | One empty state: “Select a drone on the map or in the list”. | Collapsed | UI-3 |
| 30 | Map · inspector | Drone selected | 12 facts in a 2-column grid of caps labels; altitude prints 39.30022839299909 m; mission is a raw UUID; heartbeat full UTC. | The 4 facts that matter are lost among 12. | Summary: name, state, battery + minutes left, speed, altitude (rounded), target + time to target (M5c slot). Details disclosure: position, heading, armed, heartbeat (relative), mission title link, id. | Redesigned, Collapsed | UI-3 |
| 31 | Map · inspector | Name + id | Name, then id on the next line. | Id twice (also in fleet rail). | Id moves into Details and tooltip. | Tooltip | UI-3 |
| 32 | Map · inspector | Link lost | Red banner + whole fact grid red italic + chip + command warning: “link lost” four times. | Alarm fatigue; italic red is hard to read. | One crit banner “Link lost 2 min ago · values are the last received”; facts dimmed, not red. | Removed, Redesigned | UI-3 |
| 33 | Map · inspector | Commands form | Select shows every command; “Unavailable now: ARM, TAKEOFF: …” always visible; Send far below fields. | Reads like an error on every drone. | Quick actions row (Return home, Land, Go to…) + “More commands ▾”. Unavailable ones listed in an ⓘ popover; a blocked choice says why next to Send. | Tooltip, Redesigned | UI-3 |
| 34 | Map · inspector | NACK / timeout / failed | Shown only in command log rows, big cards with payload. | Result of the action the user just took is far below. | Inline result under the action (“Refused: busy”) + compact log row; payload in an expand. | Always visible | UI-3 |
| 35 | Map · inspector | Command log | Each command a bordered card with payload, mission id UUID and full UTC. | Long; the timeline grows the page. | Compact rows: type · outcome chip · 2 min ago; payload and exact time on expand; last 5, “See all in Logs” (admin). | Collapsed, Tooltip | UI-3 |
| 36 | Map · inspector | Break something (sandbox owner) | Three buttons and a permanent warning paragraph. | Demo tool competes with real commands. | Collapsed “Break something (demo)” disclosure; drain warning moves into its confirm. | Collapsed | UI-3 |
| 37 | Map · inspector | Follow on map | Checkbox among the facts. | — | Icon toggle next to the drone name (crosshair), tooltip “Follow on map”. | Redesigned | UI-3 |
| 38 | Map · inspector | Drone not found / removed | Plain text in the card. | OK. | Empty state with “Back to fleet”. | Always visible | UI-3 |
| 39 | Missions panel | List rows | Title is raw coordinates; meta line; full UTC; under each live row “Abort the mission before deleting it” + disabled Delete. | The same sentence repeated per row; coordinates are not a name. | Title fallback “Sandbox drone 5 · 12 stops”; relative time; Launch visible on planned rows; Delete in ⋯ with the reason inside the menu. | Redesigned, Hover/focus, Removed | UI-5 |
| 40 | Missions panel | Planner | Save plan and Save and launch each with a permanent help paragraph; “Add at least one waypoint” text; Name field above everything. | Helper text that never changes is noise. | Help in an ⓘ tooltip on the buttons; one short line “Add a waypoint to save” while the stop list is empty (the save buttons are disabled then), gone once a stop exists; Save plan = secondary, Save and launch = primary. | Tooltip | UI-5 |
| 41 | Missions panel | Planner, waypoints | Each waypoint a bordered fieldset with three inputs and a Remove button. | Tall; 10 stops = a long scroll. | Compact numbered rows “1 · 32.0483, 34.7925 · 30 m ×”; edit inline; drag on the map later. | Redesigned | UI-5 |
| 42 | Missions panel | Replace live mission | Dialog exists, OK. | — | Keep; text names drone and mission title in bold. | Always visible | UI-5 |
| 43 | Mission detail | Planned | Back button, title, Rename (quiet), facts grid with “No data”, Launch + Cancel mission, Delete mission. | Fine, but noisy “No data” for progress and waypoint. | Header: ← Missions · title ✎ · state. Planned shows stops and Launch; progress hidden until active. | Redesigned | UI-5 |
| 44 | Mission detail | Active | Abort reveals two more buttons inline; Delete visible but disabled with sentence. | Destructive actions side by side. | Abort ▾ menu (Return home / Land) then confirm; Delete hidden while live. | Redesigned, Removed | UI-5 |
| 45 | Mission detail | Aborted / completed / failed / cancelled | Failure reason in a warn box; timeline with full UTC. | OK. | Outcome line at top (“Completed 4 min ago”); timeline relative with exact on hover. | Tooltip | UI-5 |
| 46 | Mission detail | Waiting to launch when drone lands | Muted line. | Easy to miss. | Accent chip “Launches when Drone 3 lands” with Cancel. | Always visible | UI-5 |
| 47 | Fleet page | Table | ID column next to Name; Actions column with “Open on map” link on every row; pager on a 5-row table. | Wide and repetitive. | Id under name on hover; whole row opens the drone; ⋯ not needed (read-only). Pager hidden when one page. | Removed, Hover/focus | UI-6 |
| 48 | Fleet page | Empty, sandbox user | “No drones. Start a simulation with New simulation in the top bar”. | Text points elsewhere. | Empty state with a New simulation button. | Redesigned | UI-6 |
| 49 | Fleet page | Battery and ETA | Bar + %. | — | Bar + % + minutes left; M5c ETA column “≈ 4 min” for flying drones. | Always visible | UI-6 |
| 50 | Missions page | Table | Created, Started, Ended: three full UTC columns; “Abort the mission before deleting it” under every live row; Delete always shown. | Half the width is timestamps. | One “When” column (“Started 3 min ago”, exact in tooltip); Launch on planned rows; ⋯ Open on map, Rename, Delete. | Removed, Hover/focus, Tooltip | UI-5 |
| 51 | Missions page | Bulk delete, live rows locked | Locked checkbox with title only. | Mouse-only reason. | Locked checkbox tooltip on focus too; bulk bar replaces the filter row. | Tooltip | UI-5 |
| 52 | Missions page | Load more | Long sentence about partial search. | — | “Showing 50 of more · Load more”. | Redesigned | UI-5 |
| 53 | Alerts page | Table | Code in caps, message, full UTC, “Acknowledged: user-id at UTC”; Acknowledge + Remove buttons on every row. | Dense and loud. | Severity chip · alert (humanised code + message) · drone · raised ago · status (Open / Acked by you · 2 min ago / Cleared). Acknowledge visible; Remove in ⋯. | Redesigned, Hover/focus, Tooltip | UI-7 |
| 54 | Alerts page | Battery alert | No Go home here (it exists only on the Map tray). | The operator on the Alerts page cannot act. | Go home on battery rows (decision 2). | Fix/new | UI-7 |
| 55 | Alerts page | Remove filtered | On the Map tray as “Remove 0 filtered alerts”. | Offered with nothing to remove. | On the Alerts page in a ⋯ next to the filters, only when matches > 0, keeps dry run + capped warning + recount. | Removed, Collapsed | UI-3 |
| 56 | Alerts page | Acked by | Shows raw user id for others. | Means nothing to a person. | “you” or “another user”, with the user id in the tooltip (the API gives only `acknowledged_by` as a UUID; no server change in this plan). | Tooltip | UI-7 |
| 57 | Logs page (admin) | Commands | Full UTC column; Mission column is a raw UUID; Show/Hide details button per row. | Hard to scan. | Relative time + “Exact time” switch; mission title looked up from the loaded missions, short id (first 8 characters, full id in the tooltip) when the mission is deleted or not loaded; chevron expands the row. | Redesigned, Tooltip | UI-8 |
| 58 | Logs page (admin) | Filters | 5 filters always open incl. two datetime fields with “(UTC, before)”. | Rarely used, always present. | Drone, type, status visible; “More filters (2)” for time range. | Collapsed | UI-8 |
| 59 | Logs page (admin) | Mission events: mission id filter | Paste a UUID. | No one has a UUID at hand. | Mission picker (search by title) that also accepts a pasted id, so events of deleted missions stay filterable. | Redesigned | UI-8 |
| 60 | Logs page | Role lost / 403 | “Not allowed” text. | OK. | Empty state with explanation. | Always visible | UI-8 |
| 61 | SkyhaulAI | Launcher | Grey secondary button “Ask SkyhaulAI”, Map page only. | Looks like any button. | Accent-soft button with AI spark; icon-only when narrow; on every page. | Redesigned | UI-2 |
| 62 | SkyhaulAI | Drawer, first open | Google notice box + checkbox + suggestions as buttons. | Consent is right, but it stays forever. | Consent card until a choice; then a one-line “Smart mode (Google) · Change”. | Collapsed | UI-4 |
| 63 | SkyhaulAI | Header | Title + “Close” text button. | — | Spark + “SkyhaulAI”, New chat (M5c PR 4), Close ×. | Redesigned | UI-4 |
| 64 | SkyhaulAI | Proposal card | Left-border card, steps as an ol, Confirm. | Left-border card is a trope; no ETA, no battery check. | Card with drone · action · target · ETA per step (M5c PR 3), battery warning chip beside an enabled Confirm. | Redesigned | UI-4 |
| 65 | SkyhaulAI | Clarify (M5c PR 5) | — | — | Up to 4 choice buttons under the question; click sends it. | Fix/new | UI-4 |
| 66 | SkyhaulAI | Pick on map (M5c PR 6) | — | — | Crosshair icon in the composer; drawer steps aside; shared pick bar on the map; point shows as a removable “Map pin” attachment. | Fix/new | UI-4 |
| 67 | SkyhaulAI | Unavailable (no running sim) | Paragraph pointing to the top bar. | — | Empty state with a New simulation button. | Redesigned | UI-4 |
| 68 | SkyhaulAI | Busy / limit / error | Warn-coloured text lines. | OK. | Status line above composer: “Busy, using simple mode” / “Limit reached, try at 14:05”. | Always visible | UI-4 |
| 69 | Dialogs | Confirm dialogs | Grey Cancel + red outline confirm. | Danger confirm should be the one solid red thing. | Ghost Cancel (focused) + solid danger confirm; target named in bold. | Redesigned | UI-9 |
| 70 | Dialogs | New simulation | Select for count, radios, checkbox. | Fine but plain. | Stepper 1–10, two choice cards (Random / Pick on map), Patrol switch. | Redesigned | UI-9 |
| 71 | Sign-in | Staff and demo | Bare form, unstyled buttons, page left as browser default. | First impression of the product. | Centered card, labels, primary Sign in, “or” divider, secondary Try the demo. | Redesigned | UI-9 |
| 72 | Sandbox screens | Starting / stopped / failed / busy / daily limit | Card with title, text, button. | OK, plain. | Same card with icon and progress for starting. | Redesigned | UI-9 |
| 73 | Phone | Map page | Header 4 rows, Try this, fleet list, map, alerts, inspector all stacked. | Map is three screens down. | Map first; fleet and inspector in a bottom sheet; alerts bar on top of the sheet. | Redesigned | UI-3 |
| 74 | Both themes | Light theme | Disabled red outline button very pale; borders 1.37:1. | Controls disappear. | --control-line; danger is text, not outline. | Fix/new | UI-1 |

## Pull requests, in order

One builder at a time, and the owner merges each PR before the next. Shared parts come first, then the Map page, so that M5c PR 3 renders the time to destination into slots that already exist and the SkyhaulAI PRs build into the new drawer. M5c rows are listed for order only; their scope stays in [m5c-skyhaulai-v2.md](m5c-skyhaulai-v2.md).

| # | PR | Scope | Component tests (one file per `.vue`, real children) | E2E locators in `tests/infra/ui` that change · journeys to run | After |
|---|---|---|---|---|---|
| 0 | _M5c PR 2 · #186_ | Extended evals (104 cases) and baseline. No UI. | — | — | merged |
| 1 | **UI-1 Foundations** | Tokens (--control-line, tints, --hover, radius/space/type), ADR 0017 addendum. AppButton variants primary/secondary/ghost/danger + sm 28 / md 32 + coarse 44 + icon slot. New: AppIcon, IconButton, RelTime (formatAgo extended: “just now” < 10 s, clock time later today, date after; exact UTC + local; serverNow), AppTooltip (hover, focus, tap; Escape), RowMenu (⋯, arrow keys, focus return), EmptyState, Disclosure. StatusChip: word + dot + tint, sentence case (decision 4); every chip and plain status text (for example the fleet row's flight state) keeps the enum in a `data-state` attribute. E2E locators read `data-state`, so the journeys that assert "ACTIVE", "COMPLETED", "PLANNED", "ACKED", "NACKED", "LANDED" or "FLYING" keep their enum assertions. Disabled controls that give a reason use `aria-disabled` instead of native `disabled`, so the reason stays reachable by keyboard. | AppButton, AppIcon, IconButton, RelTime, AppTooltip, RowMenu, EmptyState, Disclosure, StatusChip, AppSelect · unit: format.test.ts | widgets/chip.py, widgets/select.py, plus every row and panel locator that reads a status as text (switch to `data-state`) · run test_missions, test_commands, test_mission_lifecycle, test_live_fleet, test_copilot_chat, test_visitor_simulation | first |
| 2 | **UI-2 Shell and header** | AppHeader one row on every page (decision 1); AppNav with ☰ under 1000px and alert count; ConnectionBadge live / reconnecting / offline; SandboxChip → SimulationMenu; UserMenu holds identity and role; Ask SkyhaulAI launcher (spark, icon-only when narrow) moves into AppHeader; the drawer's open state and the watcher that resets the chat on an account or namespace change move from FleetView to App.vue, and FleetView's unmount reset goes, so the conversation survives page changes and is still cleared when the account or simulation changes on any page; TryThis → header pill + popover (decision 6); IdleBanner one line. | App (drawer and reset: a namespace change on a non-Map page clears the chat; leaving Map keeps it), AppHeader, AppNav, ConnectionBadge, SimulationMenu, UserMenu, TryThis, IdleBanner, and the 5 views' tests that assert the header slot | pages/app_chrome.py, panels/app_nav.py, panels/simulation.py, panels/user_menu.py, panels/copilot.py (launcher), widgets/new_simulation_dialog.py (opened from the menu) · run test_session, test_visitor_simulation, test_copilot_chat | UI-1 |
| 3 | **UI-3 Map page** | FleetView grid (rail 260 / map / inspector 340), FleetList (one line when no data, no id, no UP chip, Link lost filter, fix class clash), FleetMap (Layers popover, labels only for selected/lost/low, no dev hint), new MapPickBar for all pick modes, AlertList as a tray (folds, counts, Go home kept, Remove in ⋯, opens for a new critical); RemoveFilteredAlerts moves from the tray to AlertsView in this PR, in a ⋯ next to the filters, only when matches > 0 (dry run, cap, recount kept), so the feature is never missing between PRs, DronePanel summary + Details (rounded numbers, mission title), CommandForm quick actions + ⓘ reasons + inline result, CommandList compact, BreakSomething folded. Store: alerts gets loaded / stale state, open counts and “200+” from hasMore; tray view independent of the Alerts page filter. Reserves the ETA slots (inspector “To target”, rail sub-line). | FleetView, FleetList, FleetMap, MapPickBar, AlertList, AlertsView (Remove filtered), RemoveFilteredAlerts, DronePanel, CommandForm, CommandList, BreakSomething · unit: stores/alerts.test.ts | pages/fleet.py, panels/fleet_list.py, panels/fleet_map.py, panels/alerts.py, panels/drone_panel.py, panels/command_form.py, panels/command_log.py, panels/break_something.py, pages/alerts.py (remove_filtered moves from the tray panel to the page; test_alerts follows) · run test_live_fleet, test_commands, test_alerts, test_visitor_isolation | UI-2 |
| 4 | _M5c PR 3 · ETA_ | ETA function (Python + TS, shared vectors), rendering in the slots UI-3 made: inspector, fleet rail, Fleet page column, mission panel and page, proposal card; “Delayed” warn chip in the same places; battery warning. M5c owns ETA rendering and its component tests. | DronePanel, FleetList, DronesView, MissionDetail, MissionList, ChatProposal (ETA cases only) | none new (plan says no new E2E) | UI-3 |
| 5 | **UI-4 SkyhaulAI drawer** | ChatPanel: header with spark, New chat slot, Close ×; consent card folds to a mode line; suggestion chips; empty state with New simulation; status line for busy / limit. ChatProposal: step rows with drone · action · ETA slot, battery chip beside an enabled Confirm, per-step result chips. Composer: Pick on map icon slot, Send icon. | ChatPanel, ChatProposal | panels/copilot.py · run test_copilot_chat | M5c PR 3 |
| 6 | _M5c PR 4 · memory + New chat_ | Backend memory and richer context; New chat button in the UI-4 header. | ChatPanel (New chat) | panels/copilot.py if a journey uses New chat | UI-4 |
| 7 | _M5c PR 5 · actions v2 + clarify_ | Clarify choices as buttons under the question (UI-1 secondary sm). | ChatPanel | — | M5c PR 4 |
| 8 | **UI-5 Missions** | missions/title.ts fallback “drone · N stops”; MissionList rows (Launch visible, ⋯ Open on map / Rename / Delete with reason inside); MissionPlanner (help in ⓘ, compact stop rows, Save plan secondary / Save and launch primary); MissionDetail (header with rename, Abort ▾, outcome line, relative timeline, waiting chip); MissionsView one When column, bulk bar, short Load more. | MissionPanel, MissionList, MissionPlanner, MissionDetail, MissionsView · unit: missions/title.test.ts | pages/missions.py, panels/missions.py, panels/mission_planner.py, panels/mission_detail.py, widgets/data_table.py, widgets/confirm_dialog.py · run test_missions, test_mission_lifecycle, test_console_pages | UI-3 |
| 9 | _M5c PR 6 · places + Pick on map_ | Composer pick icon (UI-4 slot) drives the shared MapPickBar (UI-3); pin attachment chip. | ChatPanel, FleetMap/MapPickBar (AI mode) | panels/copilot.py, panels/fleet_map.py | UI-3, UI-4 |
| 10 | **UI-6 Fleet page** | DronesView: no ID column, row opens the drone, hover Open on map, chips, dimmed last battery, RelTime, empty state with New simulation. DataTable: hide pager on one page, row click slot. | DronesView, BatteryBar, DataTable | pages/drones.py, widgets/data_table.py · run test_console_pages | UI-1 |
| 11 | **UI-7 Alerts page** | AlertsView: Alert column, Status column, Go home on battery rows (decision 2), Acknowledge visible, Remove in ⋯, Open/All segmented (Remove filtered already moved here in UI-3). Acked rows dimmed below (decision 5). | AlertsView, DataTable (row actions) | pages/alerts.py, widgets/data_table.py, widgets/confirm_dialog.py · run test_alerts, test_console_pages | UI-3 |
| 12 | **UI-8 Logs** | LogsView: RelTime + Exact time switch, mission title column (short id fallback), chevron expand, More filters for time range and namespace, mission picker for the events tab (still accepts a pasted id), Refresh icon. | LogsView | pages/logs.py · run test_console_pages | UI-1 |
| 13 | **UI-9 Sign-in, screens, dialogs** | LoginView card, DemoLimitView, SandboxScreen card style, ConfirmDialog (ghost Cancel focused, solid danger confirm, bold target), NewSimulationDialog (stepper, choice cards, switch). | LoginView, DemoLimitView, SandboxScreen, ConfirmDialog, NewSimulationDialog | pages/login.py, widgets/confirm_dialog.py, widgets/new_simulation_dialog.py · run test_session, test_visitor_simulation | UI-1 |

UI-1 also adds the `ui-design` skill, the CLAUDE.md line, the `pr-review` checklist item, Stylelint and the `axe` checks (see "Keeping the line").

### Every UI PR

- Light mode: one component test per behaviour the PR promises, queried by role, label and text (`.claude/skills/web-component-tests/`).
- The `data-testid`s that E2E uses stay unless their element goes away. The owning locator class changes in the same PR, following `.claude/skills/e2e-tests/`.
- Runs `pnpm lint`, `typecheck`, `test`, `test:components:coverage` and `check:tests`, `make test-infra`, and the journeys listed for the PR.
- Checked at 1440, 1100 and 390 px, in both themes, with the keyboard only.

### Who owns what with M5c

- UI PRs own the layout and the slots.
- M5c PR 3 owns the ETA number, "Delayed", the battery warning and their tests.
- M5c PRs 4 to 6 own the behaviour of New chat, clarify and Pick on map; UI-4 only gives them a place.
- If M5c PR 3 has to go first, UI-3 takes its ETA cells as they are.

## Out of scope

- Server, contracts, permissions and the M5b mission state rules.
- A UI kit or an icon package (ADR 0017).
- New E2E journeys. Locators move with the markup, and assertions stay on cross-system outcomes.
- Place names in mission titles. The place catalog lives only in the copilot service, so unnamed missions read "drone · N stops" until the web has places.
