# 0017 · UI styling: plain CSS tokens, no UI kit

Status: proposed · 2026-11-25

## Context

Issue #47 gives the dispatcher UI a dark-first ops console look with a light theme. The map canvas also needs the theme colours, and Leaflet cannot read `var()`. The screens are few: a top bar, a list, a panel, two placeholders.

## Decision

- Plain CSS custom properties on `:root` (`web/src/styles/global.css`), plus small hand-written components (`StatusChip`, `BatteryBar`, `ThemeToggle`). No UI kit (Naive UI, PrimeVue).
- Dark values are the default. Light values apply through `prefers-color-scheme: light` and through `data-theme="light"` on the root element. `data-theme="dark"` forces dark, and an unknown value falls back to the system setting. The Pinia theme store follows that attribute; the toggle sets it.
- The theme name (`light` or `dark`) may be saved in `localStorage`. Nothing else is, and never the token (ADR 0015).
- The map reads tokens with `getComputedStyle` and re-styles on a theme change.
- IBM Plex Sans and Mono come from the `@fontsource` packages, so Vite bundles the woff2 files. No font CDN, no request to another host.
- No component hard-codes a colour. State is never shown by colour alone: chips carry text, the LOST chip a dashed border, a low battery the word LOW and a hatched bar.

## Consequences

- No new runtime dependency beyond the fonts; the bundle stays small and the DOM is plain, so `data-testid` and focus handling stay under our control.
- We write the few controls ourselves, including focus rings and keyboard handling (the list rows are real buttons). A bigger console (tables, dialogs, forms) is the point to revisit this.
- Contrast was chosen by hand for both token sets (WCAG AA for text). An automated scan was deferred to #19 and landed with the 2026-12 update below.

## Alternatives considered

- Naive UI or PrimeVue: ready-made controls and theming, but a large dependency, its own look to override, and theme tokens that the canvas map still cannot read.

## Update 2026-12 (UI refactor, UI-1)

The status stays. The refactor in `docs/product/ui-refactor-plan.md` adds to the decision without changing it.

- **Two line tokens.** `--line` is for decoration (dividers) only. `--control-line` is the border of every input, select, checkbox and outline button: it has at least 3:1 on the panel surfaces in both themes (the old `--line` had 1.3:1). New tokens `--tint-ok/warn/crit/accent` (10% of the tone on the panel) back chips and banners, `--hover` backs row and ghost-button hover, and `--radius-*`, `--space-*` and `--text-*` hold the shared geometry. The contrast of every pair was checked for AA in both themes.
- **Shared parts.** `AppButton`, `IconButton`, `AppIcon`, `StatusChip`, `RelTime`, `AppTooltip`, `RowMenu`, `EmptyState` and `Disclosure` are the only way to draw the common things. The rules are in the `ui-design` skill.
- **Still no icon package and no UI kit.** Icons are one hand-written inline SVG set in `AppIcon` (stroke, `currentColor`). A component gallery and screenshot tests stay out for now.
- **Status words** are sentence case ("Flying", "Link lost"). The enum stays in a `data-state` attribute (and the chip tooltip), which E2E locators read. The rule "never colour alone" is unchanged: a dashed outline for Link lost and critical states, the hatched bar for a low battery.
- **Machine checks in `make check`.** Stylelint fails on a colour literal outside `global.css` and on a radius or font size that is not a token, which enforces "no component hard-codes a colour". `axe-core` runs in the component tests of the shared parts (contrast, names, roles, both themes), which is the automated contrast scan deferred to #19. `pnpm check:tests` fails on `formatTimestamp(` in a template outside `RelTime` and the Logs exact-time mode.
