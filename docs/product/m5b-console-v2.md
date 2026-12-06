# M5b · Console v2: mission lifecycle and full pages

Status on 2026-12-06: **plan, awaiting the owner's approval**. Nothing is built.

## Goal and done when

A dispatcher can name, save, launch, rename, replace and delete missions with safeguards, and can work in full-page tables for Fleet, Alerts and Logs (command history and mission events) with filters and bulk actions.

## Owner decisions (2026-12-06)

- Logs show **command history and mission events**. The audit log is out of scope. The Logs page is **admin only**.
- Mission delete is **soft** and allowed only for **PLANNED and finished** missions (COMPLETED, ABORTED, FAILED, CANCELLED). A live mission (DISPATCHING, ACTIVE) must be aborted first.
- Replacing a live mission goes through a confirmation (the safeguard).
- Saving a plan without launching and launching it later already work (`PLANNED`, `POST /missions/{id}/start`, `cancel`). This milestone makes them easy to find, it does not change the state machine.
- Open question kept from earlier: acknowledging an alert re-sorts it, it does not delete it. Confirm that this is what is wanted before the Alerts page ships.

## What exists

- Missions: create (with or without `start`), list, get, events, start, abort, cancel. One live mission per drone is enforced by a partial unique index. No name, no delete.
- Soft delete pattern: alerts (ADR 0020): `deleted_at`, never returned or pushed, an audit entry and a live event, single and bulk behind a confirmation.
- Commands are listed per drone only (`GET /drones/{id}/commands`). Mission events are listed per mission only. Neither has a fleet-wide list.
- The console is one page (`FleetView`) with a side panel (drone or missions) and an alert list. There is no table component.

## Design

### Missions (backend, then UI)

- **Name:** `missions.name`, optional, up to 80 characters, plain text. Set on create (`name`) and changed with `PATCH /missions/{id}` (`name`). Validation: trim the ends, reject control characters (400), and reject a name that is empty after trimming (400; the client sends no name instead). Rename is allowed in any state of a mission that is not deleted (404 for a deleted one), writes a mission event (`renamed`) and pushes `mission.updated` (it exists and is routed per drone), so other dispatchers see the new name without a reload. A mission without a name shows "Mission to <first place or coordinates>" in the UI, computed on the client.
- **Permissions:** create, start, abort, cancel and rename keep `MISSION_WRITE`. Delete gets its own `MISSION_REMOVE` (`mission:remove`), like `ALERT_REMOVE`, held by the dispatcher, visitor (inside their namespace) and admin, not the viewer. **Owner decision (2026-12-06):** everyone who can write missions may delete them, each inside the namespaces they can see (a visitor in their own sandbox). It is not limited to the creator of the mission: if a creator-only rule is wanted, say so before PR 2. The new permission changes the contract's `x-role-permissions`, so it lands in PR 1.
- **Delete:** `DELETE /missions/{id}`. 204 when PLANNED or finished, 409 `mission_live` when DISPATCHING or ACTIVE, 404 across namespaces and for an already deleted mission. Soft: sets `deleted_at`, writes an audit row, pushes `mission.removed` on the socket. It is a compare-and-set like start and cancel (`cas_update` on the allowed states and `deleted_at IS NULL`), so a delete racing a start has exactly one winner. A concurrency test proves it. Deleted missions are never returned by list, get or events. The live-drone unique index is untouched (deleted rows are never live).
- **Replace the live mission:** no new endpoint. A launch needs the drone LANDED or ARMED (`expected_flight_state`), and after a RETURN_HOME abort the drone first flies home, which can take minutes. So the order is: (1) the UI asks ("Drone 3 is flying 'Harbour run'. Abort it with RETURN_HOME and launch the new plan when it lands?"); (2) save the new plan as PLANNED; (3) abort the live mission; (4) show "Launches when Drone 3 lands" and start the plan when the old mission is ABORTED and the drone reports LANDED, or when the dispatcher clicks Launch. "Free" means exactly that. The plan is saved before anything is aborted, so closing the tab at any step loses nothing, and a PLANNED mission is left for a manual Launch. If the drone does not land within a time limit, the UI stops waiting and says so. A tab-bound wait is a known limit: the launch after landing is only automatic while the page is open.
- **Plan without launching, launch later:** the planner shows "Save plan" and "Save and launch" with a one-line explanation, and the mission list shows Launch on each PLANNED row.
- Contract first: OpenAPI and the generated client change in the first PR, and the socket event gets its schema.

### Shared table and pages (UI, plus two list endpoints)

- **One `DataTable` component:** sortable columns, filter slot, page size, row selection, a bulk-action bar with a confirmation, empty and error states, keyboard and screen reader support. Component tests for the table, one file per component as usual.
- **Routes:** `/fleet`, `/alerts`, `/logs` next to the map page. A top-bar navigation links them. Alerts and Fleet keep their small panels on the map page.
- **Fleet:** name, state, battery, last seen, mission. Filters: state, battery band, text. Actions: open the drone on the map, delete (admin, existing soft delete).
- **Alerts:** severity, code, drone, time, acknowledged. Filters: severity, code, acknowledged, text. Actions: acknowledge, remove selected, remove filtered (the existing alert removal API).
- **Logs (admin only):** two tabs. Commands: time, drone, type, status, duration, with filters for drone, type and status. Mission events: time, mission, drone, event, with filters. New read-only endpoints `GET /commands` and `GET /mission-events`, namespace-scoped, paged (cursor), admin permission. A new permission `LOGS_READ` (`logs:read`), held by the admin only, guards both endpoints (reusing `AUDIT_READ` would misname it). It is added to the contract's `x-role-permissions` in PR 1. The route guard hides the page for other roles and the server refuses them (403), as the rules require. Order: newest first on both tabs. Mission event filters: mission, drone, event type, time range. Command filters: drone, type, status, time range.

## Pull requests, in order

| # | PR | Layer of the proof |
|---|---|---|
| 1 | Contracts: mission `name`, rename, delete, `mission.removed`, `mission:remove` and `logs:read` permissions; new list endpoints for commands and mission events | contract tests |
| 2 | Backend: name, rename, soft delete with audit and live event, 409 for a live mission, namespace 404, route-walking test updated | unit and integration |
| 3 | Mission UI: name field, rename, delete with confirmation, Launch on planned rows, replace-live-mission confirmation | component tests |
| 4 | `DataTable` component and the navigation | component tests |
| 5 | Alerts page and Fleet page | component tests |
| 6 | Backend list endpoints for Logs, admin only | unit and integration, 403 for other roles |
| 7 | Logs page | component tests |
| 8 | E2E: one journey for the mission lifecycle, one for a page with a bulk action. Everything else stays lower | API and UI E2E |

PRs 4 and 6 are independent of the mission work. One builder at a time, each PR merged by the owner before the next.

## Risks

- A fleet-wide commands list can grow large: reuse the existing keyset paging (`pagination.py`, `(ts, id)`, default 50, maximum 200) and a default window of the last 24 hours. Do not write a second paginator.
- Visitors have their own namespace and no Logs page. An admin sees the staff namespaces and their own sandbox only (ADR 0019, `tenancy.py`), never another user's sandbox, so a namespace column and filter are included. The new endpoints read through `scoped_select`, and the tenancy test walks them.
- Soft-deleted missions keep their events. They are hidden, not purged.
