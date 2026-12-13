# 0026 · Dispatcher selection and operational feedback

Status: proposed · 2026-12-13 · #216

See the [delivery plan](../product/dispatcher-ux.md). This proposal retains [alert removal](0020-alert-removal.md), [mission removal](0023-mission-names-and-removal.md) and [copilot confirmation](0025-skyhaul-ai-v2.md).

## Context

The selected aircraft and open mission currently have independent lifetimes. Switching from an aborted patrol to another aircraft can leave the old route on the map. Battery escalation creates two separate events, each with a return action. A command receipt and observed flight state arrive independently.

## Proposed decision

### Selection

Keep the existing Pinia stores as owners of aircraft selection and mission data. Coordinate changes through explicit actions. Opening a map mission selects its owner and shows its route. Changing or clearing aircraft closes an incompatible detail and clears its overlay. Loading an unknown or removed owner must never leave actionable controls bound to the previous owner. A mission history row may still be read without a live aircraft.

Use the latest navigation intent to discard stale loads, including A → B → A. Explicit deep links take precedence over remembered state. Restore only valid in-memory context for the same account and simulation. Reset on sign-out, account change and namespace replacement. Keep drafts scoped by aircraft, invalidate obsolete inputs and never restore a command confirmation from saved workspace state or automatically send. SkyhaulAI owns its conversation independently. An unconfirmed proposal survives page changes within the same session and resets on account or simulation change.

### Command evidence

Only fresh, known preconditions justify blocking. A mission ID can arrive late or outlive the last status. Treat it as advisory. Show any conflict before target entry, preserve the draft on rejection and keep abort and redirect as separate deliberate actions. Stale telemetry must not disable uncertain commands. Render last-known age and delivery uncertainty.

Keep the existing shared battery alert action and per-event result. Reuse the per-aircraft send guard and correlate the response by command ID. Pending, accepted, rejected, timed out and observed returning are distinct. During a pending request guard both surfaces against repeat sends. When fresh state confirms returning, show the disabled reason on both rows. Re-evaluate on state change, link loss and reconnect. A receipt alone cannot permanently disable an action. Never present acceptance as arrival. Treat this as UI guidance, without changing simulator eligibility or promising exactly-once delivery across clients.

### Scope

Preserve per-alert IDs, severity, counts, acknowledgement, clearing, removal and history. Keep Go home on the tray and Alerts page for authorized roles. Never combine event records or silently acknowledge them. Preserve the server’s permission and tenant checks. No new REST, socket, broker, persistence or model contract is needed for P0.

## Alternatives and consequences

Independent selections allow comparison but can associate controls with the wrong route. Explicit pinning is deferred. Blocking Go to from the last mission ID would strand operators with stale data. Collapsing battery events into a shared incident requires definitions for recovery, recurrence and shared acknowledgement before a separate contract proposal. A new archive operation and automatic multi-command redirects are outside this decision.

Browser state can become stale. On reconnect reconcile authoritative data before making claims about live state. A recovered command may still be rejected by the drone. Keep the reason and a deliberate recovery path visible.
