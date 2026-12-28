---
name: ui-design
description: The design rules of the Skyhaul dispatcher UI - what is always visible and what hides, the visual language, the design tokens and the shared parts. Use whenever you add or change anything a user sees in web/ (a component, view, style, icon, status word or time), write a UI section in an issue, or review a UI change.
---

# Skyhaul UI design

The console is for an operator who must see what matters at a glance. The plan and its reasons are in `docs/product/ui-refactor-plan.md`; this skill is the short version to build and review against. The repo is the single source of truth: tokens in `web/src/styles/global.css`, shared parts in `web/src/components`, rules here. Mockup artifacts are a reference only.

## 1. Tiers: where does a fact go?

| Tier | What goes there |
|---|---|
| Always visible | Drone name, flight state, link when it is not UP, battery with minutes left, open alerts by severity, the one next action, a blocked reason at the moment of action, errors, the result of the action just taken. |
| Hover, focus or tap | IDs, exact times, coordinates, payloads, Delete and Remove (in a ⋯ menu), secondary row actions. The ⋯ button is always visible on touch (`pointer: coarse`) and on the focused or selected row. |
| Collapsed | Empty panels fold to one line. Rarely changed filters sit behind one button with a count. Demo tools and drone details fold. |
| Removed | Repeated messages (one message per fact), dev hints, permanent helper text, "UP" chips on healthy drones, actions with nothing to act on. |

- Do: "Link lost 2 min ago" once, in one place. Don't: say it in a banner, a chip, a dimmed grid and a command warning.
- Hidden is never unreachable: everything on hover is also on focus and tap, and in the accessible name or description.
- An issue with UI has a "UI" section: what is always visible, what goes on hover, and the empty, loading and error states.

## 2. Shared parts: the only way to draw the common things

A feature composes these. It does not style its own buttons, chips, times, menus or icons.

| Need | Use |
|---|---|
| Button | `AppButton` (`primary`, `secondary`, `ghost`, `danger`; `solid` fills a danger confirm; `sm` 28 px, `md` 32 px; `icon` slot; `reason` with `disabled`) |
| Icon-only button | `IconButton` (28 px, `label` is the accessible name and the tooltip) |
| Icon | `AppIcon` (hand-written SVG set; add an icon there, never a package or inline SVG) |
| Status | `StatusChip` (word, dot, tint) |
| Any time in a cell or row | `RelTime` |
| Tooltip | `AppTooltip` (hover, focus, tap; Escape closes) |
| Rare or destructive row action | `RowMenu` (⋯). With `text` it is a labelled "Abort ▾" for a choice between two ways to do one thing. A menu item that is off keeps focus and shows its `reason` inside the item |
| Nothing here yet | `EmptyState` (icon, one line, the action that fixes it) |
| Folded section | `Disclosure` |
| Pick mode on the map | `MapPickBar` |
| Choose one of two to five options in place (a filter, a view) | `SegmentedControl` |
| A one-time next step for a new visitor, on the map | `FirstActionCard` (below) |

- Do: `<AppButton variant="primary">Launch</AppButton>`. Don't: `<button class="launch">` with its own colours.
- One primary button per area, for the next action. A danger button is red text; only the final confirm in a dialog is a solid red button (`<AppButton variant="danger" solid>`).
- A disabled control that has a reason uses `<AppButton disabled reason="...">` (`aria-disabled`, still focusable), never a native `disabled` that hides the reason from the keyboard. Every disabled action says why, in a tooltip or inline at the point of action.
- Status is a word, a dot and a tint, never colour alone. The enum stays in `data-state` (E2E and tools read it), the word is sentence case: "Flying", "Link lost". Plain status text (the fleet row's flight state) has `data-state` too.
- Times are relative with the exact UTC and local time in the tooltip: `<RelTime :iso="..." />`. `formatTimestamp(` in a template is only for `RelTime` and the Logs "Exact time" mode (`pnpm check:tests` fails otherwise).
- Icon-only control: `IconButton` with a `label`. Under 1100 px a labelled button may drop its text and keep the same accessible name, a tooltip and a 44 px touch target. In the header, Ask SkyhaulAI and Send feedback already drop it under 1280 px, and the offline chip says only "Offline" and the age under 1440 px, with the whole sentence in its text and a tooltip on focus: an admin's six links leave no room for more (issue 245).

## 3. Tokens (`web/src/styles/global.css`)

Both themes, WCAG AA. Component CSS uses `var(--token)` for colour, radius and font size. Stylelint (`pnpm lint`, in `make check`) fails on a colour literal outside `global.css` and on a radius or font size that is not a token.

| Token | Use | Don't |
|---|---|---|
| `--control-line` | Borders of inputs, selects, checkboxes, outline buttons (3:1 on the surface) | Use it for dividers |
| `--line` | Decorative dividers and panel edges only | Use it as the border of a control (1.3:1, too faint) |
| `--tint-ok/warn/crit/accent` | Chip and banner backgrounds, 10% of the tone on the panel | Put body text in the tone colour on another surface without checking contrast |
| `--hover` | Row and ghost-button hover | A second hover colour |
| `--muted`, `--accent`, `--ok`, `--warn`, `--crit` | Text | Hard-code the hex, or use a tone as the only signal |
| `--radius-sm/md/lg` | 4 px chips, 6 px controls, 10 px panels | `border-radius: 8px` |
| `--space-1..5` | 4, 8, 12, 16, 24 px | Odd gaps such as 5px or 14px |
| `--text-xs/sm/md/lg/xl` | 12 meta, 13 dense rows and controls, 14 body, 16 panel title, 20 page title | `font-size: 11px` |

- Type: 20/600 page title, 16/600 panel title, 14 body, 13 dense, 12 meta. Sentence-case labels; capitals only in table headers. Plex Mono only for IDs, coordinates, exact times and numbers in tables.
- Rows are 36 px (dense tables 32 px). One panel per column, sections separated by space rather than more borders.
- Focus ring: 2 px `--focus`, never removed. Everything interactive is keyboard reachable; inputs have labels.
- The map's Leaflet colour reads (`getComputedStyle` of a token) stay in script. They are not literals.
- A new colour or size is a new token in `global.css` with its contrast in both themes, not a literal in a component.

### The first-action card (issue 431)

A card at the foot of the map that leads a new visitor to one real thing, then gets out of the way. Its rules are in `stores/firstAction.ts`; the card only draws them.

- One card at a time, in one place: the first order, then its result, then "Or just ask." It is part of the page, not a dialog: no scrim, it never takes the focus when it appears, and the map, list and panel stay usable around it.
- After the visitor's own press it keeps their place: the new heading (`tabindex="-1"`) when the pressed button goes away, the map after Close, the pick bar's Cancel after Go to. A result that arrives by itself moves no focus.
- Each step does the real thing through the normal path (a command through the commands store, Go to through the panel's own map pick, the chat with a request in its box, unsent). It never accepts, skips or hides a notice.
- One primary button. The × is labelled ("Not now", then "Close") and ends the sequence for good: no timer, and it never comes back by itself. A lasting guide (Try this) stays in the header.
- The result is said once, in one `role="status"` line, with a `StatusChip`. A refusal or a timeout says why, in the same line.
- Under 1000 px it keeps only its title, the outcome and the buttons, full width, with 44 px targets, so the selected drone stays in view above it. It has no animation.
- It steps aside while a map pick runs, and hides while the chat is open.

## 4. A pattern the skill does not cover

Make a mockup artifact first. Once the owner approves it, add the pattern here and to the shared parts in the same PR as the feature.

## 5. Check before you finish

- [ ] Buttons, chips, times, icons and menus come from the shared parts.
- [ ] Every fact is in its tier; nothing repeats; empty, loading and error states are handled.
- [ ] No colour literal, radius or font size outside the tokens; both themes look right.
- [ ] Hidden things are reachable by focus and tap; disabled controls say why.
- [ ] Status text has `data-state`; the component test has an axe check for a new shared part.
- [ ] Checked at 1440, 1100 and 390 px, in both themes, with the keyboard only.
