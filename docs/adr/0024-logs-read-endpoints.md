# 0024 · Logs read endpoints

Status: accepted · 2026-12-06

Amends [ADR 0011](0011-auth-and-roles.md) (new permission `logs:read`). Uses the scoping of [ADR 0019](0019-visitor-sandboxes.md) and the removal rule of [ADR 0023](0023-mission-names-and-removal.md). Plan: [`docs/product/m5b-console-v2.md`](../product/m5b-console-v2.md) (Logs).

## Context

The Logs page (admin only) shows two tables: the command history and the mission events, with filters, newest first. Commands are listed today only per drone (`GET /drones/{drone_id}/commands`, `fleet:read`) and mission events only per mission, oldest first. Neither answers "what happened across the fleet in the last hour".

## Decision

- **`logs:read`**, held by admin only, guards both lists. Reusing `audit:read` would misname it: these are fleet records, not the audit log. Viewer, dispatcher and visitor get 403. It is in the contract's `x-role-permissions`.
- **`GET /commands`**: every command the caller may see, newest first by `created_at`, keyset paging as `GET /alerts` (limit 1 to 200, opaque cursor). Filters: `drone_id`, `type` (CommandType), `status` (CommandStatus), `since` (inclusive) and `until` (exclusive) on `created_at`.
- **`GET /mission-events`**: every mission event the caller may see, newest first by `ts`, same paging. Filters: `mission_id`, `drone_id`, `kind` (the event field is `kind`, so the query parameter is too), `since`/`until` on `ts`.
- **The cursor is a position**, `(created_at, id)` or `(ts, id)` of the last row, ties broken by id. It is not bound to the filters: sent with other filters it still means "rows after this position". A cursor of the other endpoint is a 400 (its id does not parse).
- **Scoping** goes through `skyhaul_api.tenancy`: commands through `scoped_select(Command)`, events through `scoped_live_mission_events()`, which joins each event to its mission and scopes on the mission's namespace (events have no namespace column). Staff see every namespace outside the sandboxes plus their own sandbox, so an admin never sees another user's sandbox; a filter value of another namespace matches nothing (200, empty), it is not an error.
- **Removed missions**: their events are never listed, as everywhere else (ADR 0023). Their commands stay in the command log: a command is a message that was sent to a drone, and it says nothing about the mission's name or content. The admin sees `mission_id` and nothing more.
- **What an entry holds.** A command entry is the `Command` shape plus `namespace` and `duration_ms`, **without the payload** (the query defers the column, so the database does not read it either). `duration_ms` runs from `created_at` to `replied_at`, clamped at 0 because the two come from different clocks (database and ingestor), and is null while there is no reply (PENDING, SENT, FAILED, TIMED_OUT). `late` means the reply arrived after the command had become TIMED_OUT (or FAILED): the late reply still wins, so the status is then ACKED or NACKED, `late` is true and `duration_ms` is the full latency to that reply. The payload holds only contract-validated command parameters (positions, altitude, speed, waypoints), nothing secret, and `GET /commands/{command_id}` already returns it; it is left out to keep log pages small (a START_MISSION carries every waypoint). A mission event entry is the event (`id`, `mission_id`, `ts`, `kind`, `data`) plus the mission's `name`, `drone_id` and `namespace`. `data` is written only by the API and the ingestor, with small fixed shapes.
- **Bad query values** (unknown type, status or kind, a malformed drone id or mission id, a date-time without a zone, a bad limit or cursor) are 400 `bad_request` or `bad_cursor` without echoing the value, as on `GET /alerts`.
- **No rate limit**, as for the other reads.

## Consequences

- The isolation walk covers both paths for every caller.
- The web permission table must add `logs:read` to admin (its test compares it with the contract).
- Paging is by `(created_at, id)` and `(ts, id)`; the existing indexes do not cover a fleet-wide newest-first scan, so each page is a scan and a sort (for events, after the join to `missions`). No index now. Sandbox purges keep sandbox rows small, but staff history never shrinks: add `commands (created_at DESC, id DESC)` and `mission_events (ts DESC, id DESC)` when either table passes about 1 million rows or a page query takes more than about 200 ms.

## Alternatives considered

- `audit:read`: names the wrong thing, and would tie the two pages together forever.
- Exposing the payload in the list: no secret in it, but large rows for little use in a table.
- Keeping events of removed missions: contradicts ADR 0023 (a removed mission is never returned).
