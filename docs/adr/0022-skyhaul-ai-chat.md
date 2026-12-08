# 0022 · SkyhaulAI chat contracts and confirmation

Status: accepted · 2026-12-02

Amended by [ADR 0025](0025-skyhaul-ai-v2.md): conversation memory replaces "each message stands alone", up to ten actions (actions v2), one Gemini retry, and a validated map click may supply coordinates besides the catalog.

## Context

A sandbox owner can ask about the simulated fleet or request a flight in plain language.
The browser needs a stable API for reviewing and confirming a proposal. Model output
crosses a separate trust boundary before it can become a proposal.

## Decision

Copilot is a separate service so a slow provider call cannot block the fleet API process.
It holds the model key and a Redis user restricted to `copilot:*`. It has no database,
broker or JWT credentials. For both endpoints it passes the caller's bearer token to the
fleet API and checks that the caller owns a running sandbox (ADR 0019). An admin's
normal fleet is outside chat scope. Context includes only that sandbox's drones and alerts.

The browser uses the [Copilot HTTP contract](../../contracts/openapi/copilot-api.v1.json).
The provider and the rule parser produce the same [v1 action document](../../contracts/copilot/actions.v1.schema.json).
These interfaces have separate consumers and release cycles. Version each independently of
the drone envelope and of each other. A breaking action change gets a new schema file
and version discriminator. ADR 0005 continues to govern the broker protocol.

Each message stands alone. Validate the entire output before planning any step. Accept
one to three actions. Resolve drone IDs against the owner's current sandbox and place IDs
against the local demo-area catalog. Only the catalog supplies coordinates. Names, alerts
and NACK details are untrusted data. Render questions, answers, errors and cards as plain text.

For a flight to a place, show GOTO for a drone in flight, create and start a one-stop
mission for a landed or armed drone, or show abort-with-RETURN_HOME followed by GOTO
for a drone on a mission. The card names the destination and warns when a patrol will end.
Keep the ordered steps server-side for 60 seconds under the owner, namespace and proposal ID.
Confirm takes only the ID. Consume the owner's proposal once with Redis GETDEL and re-read
state before executing. A changed plan executes zero steps. A foreign, expired or used
ID returns 404. A foreign lookup cannot consume the owner's proposal.

Pass the same token to each fleet operation and use an idempotency key wherever supported.
On failure, report the accepted steps and the first failed step. Existing socket events
supply the eventual drone ACK or NACK. An accepted fleet API request alone cannot establish delivery.

Gemini gets one attempt with an eight-second timeout. The rules provider handles outages,
spent global quota and ineligible visitors. Sending data to Google requires the notice and
age acknowledgement and an eligible trusted country. Unknown country defaults to rules.
Redis enforces visitor and global budgets and tracks proposals. If it is down, refuse chat.
PR CI uses the fake model. The quota and structured-output checks precede provider implementation.

## Consequences

The browser can review a proposed operation without gaining a new command endpoint.
Contract tests cover wire shapes now. Later PRs prove ownership, expiry, confirmation
races and delivery at the layers that exercise those behaviours (ADR 0021).
