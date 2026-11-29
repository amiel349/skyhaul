# M3b visitor sandboxes: implementation plan

Decision and reasons: [ADR 0019](../adr/0019-visitor-sandboxes.md). Contract: new paths in [`contracts/openapi/fleet-api.v1.json`](../../contracts/openapi/fleet-api.v1.json) and the `sandbox.updated` socket event, written by the architect in issue 1. Seven issues, landed in this order; each keeps `make check` green on its own, and every issue after 1 builds against the contract from 1.

## Order of work

1. **Contracts** (architect)
2. **Namespace scoping and the isolation test** (backend)
3. **Socket rooms per namespace** (backend)
4. **Visitor sessions** (backend)
5. **Sandbox manager and reaper** (backend; deploy part with automation)
6. **Faults** (backend)
7. **UI** (frontend; can start against fake endpoints after 1, merges after 5 and 6)

Issues 2 and 3 change no behaviour for staff, so they can merge while the feature is off. Until 5 merges, `SANDBOX_ENABLED` stays false everywhere.

## 1. Contracts (architect)

- OpenAPI: `POST /auth/visitor` (`@public`, 201 with the ADR 0018 session body plus cookies; 429 `visitor_daily_limit`); `GET /sandbox` (the caller's current sandbox or 404); `POST /sandbox` (body `drone_count` 1..10 default 5, `positions` absent for random or an array of `drone_count` points inside the demo area, `patrols` bool; 202; 409 `sandbox_active` while one is STARTING or STOPPING; 429 `sandbox_daily_limit`; 503 `sandbox_capacity`); `DELETE /sandbox` (202, idempotent 204 when none); `POST /sandbox/faults` (body `drone_id`, `action` enum `LINK_LOSS_30S`, `NACK_NEXT`, `BATTERY_DRAIN`; 202; 404). Schema `Sandbox`: `namespace`, `state`, `drone_count`, `drone_ids`, `patrols`, `idle_expires_at`, `error` (code only).
- Role enum gains `visitor`; error codes above added to the shared error schema.
- Socket event `sandbox.updated` (payload `Sandbox` plus `namespace`).
- Demo-area bounds: positions validated against `contracts/geo/demo-area.v1.json` (server side; the schema only fixes the shape).
- Golden examples in `contracts/examples/api/`; `make contracts` regenerates the TS types. As with session refresh, the contract lands on a branch and merges with the backend issue that first implements each path, so `make openapi-check` stays green.

### Where the contract lives (#81)

Branch `feat/sandbox-contract`, one commit per consuming issue, stacked in the plan's order. Each backend issue cherry-picks its commit onto main (the earlier ones are already merged), runs `make contracts` if the generated TS conflicts, and makes `make openapi-check` pass in the same PR. Every commit keeps the contract tests, `make contracts-check` and `pnpm typecheck` green on its own.

| Commit subject ends with | Lands with | What `make openapi-check` needs from the server |
|---|---|---|
| `(for #82)` | #82 | `Role.VISITOR`, the visitor permission set, `sandbox:use`, the new info text |
| `(for #83)` | #83 | nothing (components only); merge with #83 because only then is `namespace` sent |
| `(for #84)` | #84 | `POST /auth/visitor`, the `/users` descriptions |
| `(for #85)` | #85 | `/sandbox`, the `sandbox` tag (before `health`), `sandbox.updated` in `x-socketio` |
| `(for #86)` | #86 | `POST /sandbox/faults` |

Decisions made while writing it:
- `StaffRole` (admin, dispatcher, viewer) for `UserCreate` and `UserUpdate`: an admin can never assign `visitor`. `GET /users` lists staff only; `PATCH /users/{id}` on a visitor is 404. The server's marshmallow user schemas must keep the staff roles when `Role.VISITOR` is added.
- `POST /auth/visitor` takes the JSON body `{}` (closed object), so a cross-site form cannot start a session (415 otherwise); a refresh cookie sent along is revoked first, as on login.
- With `SANDBOX_ENABLED=false`, `/auth/visitor` and every `/sandbox` path answer 404 `not_found`; the UI falls back to the login page.
- `POST /sandbox` with a RUNNING sandbox is New simulation (stop, then start with a new namespace); 409 `sandbox_active` only while STARTING or STOPPING.
- `GET /sandbox` returns the most recent sandbox in any state, so the UI can show STOPPED or FAILED; 404 only if the visitor never started one.
- `Sandbox.error` is a `SandboxError` code: `heartbeat_timeout`, `simulator_error`, `operation_timeout` (FAILED), `idle_expired`, `simulator_lost` (STOPPED by the reaper); null when the visitor ended the run. `idle_expires_at` is null unless RUNNING.
- Error statuses: `visitor_daily_limit` and `sandbox_daily_limit` 429, `sandbox_active` 409, `sandbox_capacity` 503. `sandbox_required` is a `connect_error` message, not an HTTP code.
- `alert.removed` gains an optional `namespace` (ADR 0020's note for #82); one event per namespace.
- `POST /sandbox/faults` answers 202 without a body; an unknown action is 422 `validation_failed` like every body error of this API (not 400).

## 2. Namespace scoping and the isolation test (backend)

- **Migration `0008_namespaces`** (0007 is `alert_removal`): `namespace text not null` on `drones`, `missions`, `alerts`, `commands`, backfilled with `split_part(drone_id, '-', 1)` (missions from their drone), index on each. Check constraint: matches `^[a-z0-9]{1,16}$`. The same migration adds `visitor` to the `user_role` enum: the isolation walk needs visitor rows and the visitor permission set (`Role.VISITOR`, `sandbox:use`), so both move here from issue 4 together with the contract's role commit.
- Until issue 5 there is no `sandboxes` table. The principal's namespace comes from one function (`visitor_namespace(user_id)`) that issue 5 implements against `sandboxes`; the isolation test sets it per user. A visitor whose namespace is `None` sees nothing: empty lists and 404, never the unscoped query. `scoped()` must branch on the role, not on `namespace is None`.
- Alert removal (ADR 0020) is scoped too: see "For #82" in [`alert-removal.md`](alert-removal.md).
- **`skyhaul_api/tenancy.py`**: `Principal(user, role, namespace | None)` built once per request in the auth hook; `scoped(select, principal)` adds the filter for the four models; `get_scoped_or_404(model, id, principal)`. Every route and service function in the fleet, mission, alert and command modules uses them; a lint test greps those modules for `session.get(` / bare `select(Drone|Mission|Alert|Command)` outside `tenancy.py`.
- New rows take their namespace from the drone they belong to, never from the request body.
- **Isolation test** (API layer, test client): two visitor principals A and B (created directly in the DB, since issue 4 is not merged yet), each with a drone, a mission, an alert and a command. Walk every path and method of the OpenAPI contract with a table of fixtures; A on B's ids expects 404 (or 403 where the visitor role lacks the permission); A's lists contain no B row. A contract path without a table entry fails.
- Staff tests unchanged; the access control walk still passes.

## 3. Socket rooms per namespace (backend)

- `realtime/socket.py`: on connect, staff join `all` plus `role:<role>`; a visitor joins `ns:<namespace>` from their sandbox row (no sandbox: connect refused with `sandbox_required`).
- Fan-out: room from `drone_id` (`DRONE_ID_RE`, prefix) to `ns:<prefix>` and `all`; `command.updated` additionally to `role:dispatcher` and `role:admin` as today, and to `ns:<prefix>`; events with a `namespace` field go to `ns:<namespace>` and `all`. An event with neither is dropped and logged. `alert.removed` is emitted once per namespace with that field (a staff bulk removal can span several).
- Helper `disconnect_namespace_user(user_id)` for issue 5.
- Tests: unit for the room function; Socket.IO test client: a visitor of A receives A's `drone.updated` and never B's; staff receive both.

## 4. Visitor sessions (backend)

- **Migration `0009_visitor_users`**: `users.password_hash` nullable with `CHECK (password_hash IS NOT NULL OR role = 'visitor')` (the enum value itself came with issue 2).
- `POST /auth/visitor`: creates the user, starts a refresh family; `refresh_ttl(visitor)` = `VISITOR_SESSION_TTL_S` (7200); `access_claims` adds `ns` when a sandbox exists. Login with a visitor address always fails like an unknown email.
- Permission set `visitor` and `sandbox:use` are already in the role table (issue 2); this issue only issues visitor sessions.
- Rate limits: 30 visitor sessions per IP per day, 5/min per IP. Client IP through one function `client_ip(request)` (trusted header added in M7).
- Audit `auth.visitor` (success, no IP beyond what audit already stores).
- `flask skyhaul prune-visitors` (also run by the reaper): delete visitor users with no live family and no non-terminal sandbox.
- Tests: API (session issued, cookies as ADR 0018, permissions, 429), unit for `refresh_ttl`.

## 5. Sandbox manager and reaper (backend; deploy with automation)

- **Migration `0010_sandboxes`**: table per ADR 0019, partial unique index `(user_id) WHERE state IN ('STARTING','RUNNING','STOPPING')`, index on `(state, last_activity_at)`. Grants for `skyhaul_api`.
- **`skyhaul_api/sandbox/`**: `control.py` (the only control-API client, base URL and token from env, 5 s timeouts, token never logged; a fake for tests); `manager.py` (`start`, `stop`, `restart`, transitions only by conditional update); `worker.py` (bounded pool of 4); `reaper.py` (30 s loop under `pg_try_advisory_lock`). The reaper's `simulator_lost` rule stops a RUNNING sandbox only when none of its drones has had a heartbeat for **60 s** (ADR 0019 said 30 s; raised in #86 so that `LINK_LOSS_30S` on a one-drone sandbox, 30 s of silence plus a heartbeat period and the ingest delay, never ends the run).
- Start sequence and stop sequence exactly as in the ADR; capacity under `pg_advisory_xact_lock`; namespace `sb` + 10 base32 chars; positions random inside the demo area or as given; patrols built from the demo area.
- Ingestor: skip the `telemetry` insert for `sb` namespaces; link watchdog only alerts for registered drones.
- Activity: auth hook updates `last_activity_at` for visitors at most every 30 s. `idle_expires_at` in the `Sandbox` schema.
- Limiter keys `rl:sbx:<ns>:<bucket>` from `skyhaul_fleet_core.keys`; per-sandbox limits from the ADR on commands and mission writes.
- Settings: `SANDBOX_ENABLED`, `SANDBOX_MAX_DRONES_TOTAL` (40), `SANDBOX_IDLE_S` (600), `SANDBOX_DAILY_PER_IP` (10), `SIM_CONTROL_URL`, `SIM_CONTROL_TOKEN` (no defaults for the last two when enabled).
- Deploy (automation): a `demo` compose profile with the simulator on the internal network only, no published control port; the `test` profile unchanged.
- Tests
  - Unit: namespace generator (pattern, `sb` prefix), random positions inside bounds, state machine table.
  - API with the fake control client: start → RUNNING after fake heartbeats; heartbeat timeout → FAILED and the fake saw a reset; stop is idempotent; capacity 503 at 41 drones; daily cap 429; restart gives a new namespace and disconnects the socket.
  - Integration (Testcontainers Postgres, one test each): concurrent starts by one user give one 202 and one 409; stop during start ends STOPPED with nothing left in the fake; two reapers, one acts.
  - E2E (automation, real simulator, after merge): auto-start shows 5 drones; stop clears them; idle expiry with a shortened `SANDBOX_IDLE_S`.

## 6. Faults (backend)

- `POST /sandbox/faults`: drone through `get_scoped_or_404`; fixed mapping table action → simulator body; 6/min per sandbox; audited as `sandbox.fault` with the action only.
- The fault limiter key is `rl:sbx:<ns>:faults`, so the stop's `sandbox_limit_pattern` SCAN deletes it with the others.
- The reaper's `simulator_lost` threshold is 60 s (section 5), twice `LINK_LOSS_30S`.
- Tests: API with the fake control client (each action sends exactly its fixed body; other namespace 404; unknown action 422; 429); a reaper pass leaves a one-drone sandbox whose drone has been silent for the link loss plus 5 s RUNNING.

## 7. UI (frontend)

- Visitor start: no session on load → `POST /auth/visitor`, then `POST /sandbox` with defaults; a STARTING screen until `sandbox.updated` says RUNNING; 503 → busy page; 429 → daily-limit page.
- **New simulation** dialog: drone count 1..10, random or pick on the map (reuses the GoTo map picker of #71), patrols toggle; confirms that the current run ends.
- **Stop** button; stopped state with "Start again".
- Idle banner 2 minutes before `idle_expires_at`, "Keep going" sends one call; expired state offers a new simulation.
- Fault buttons on the drone panel (three actions); try-this checklist (send a GoTo, start a patrol, cut a link, acknowledge the alert), ticks driven by observed events, kept in `sessionStorage` (not a credential).
- Staff UI unchanged; visitor hides users and audit.
- Tests: one component test file per new `.vue` with per-component fakes; a store unit test for the start flow and the 503/429 branches.

## 8. Admin sandboxes and private sandboxes (#111, backend)

ADR 0019, amendment "admins run sandboxes, and staff never see another user's". The issue's "admins still see every namespace" was changed by the product owner during the work: staff see the fleet outside the sandboxes, and an admin also their own sandbox, never another user's.

- `ROLE_PERMISSIONS[ADMIN]` gains `sandbox:use`; contract role table, `Role`, `Sandbox`, `SandboxUpdatedEvent`, `SocketAuth`, `CommandUpdatedEvent`, `AlertRemovedEvent`, `DroneCreate`, `NotFound` and the `/sandbox` descriptions updated in the same PR.
- `principal_for`: every `sandbox:use` holder gets their live sandbox namespace (`Principal.namespace`). `scoped()` for staff: `NOT LIKE 'sb%' OR namespace = :own`.
- Guard: activity (`manager.touch`) whenever the principal has a namespace (visitor or admin).
- `POST /drones`: 422 for an `sb` id.
- Rate limits: faults per sandbox for admins too (`Principal.namespace`); commands and mission writes keep the staff (per-user) counters; start caps unchanged (same route).
- Rooms: `rooms_for` adds `ns:<own>` for an admin with a sandbox; `route()` sends sandbox-namespace events to `ns:<ns>` only. `namespace_changed(user_id, namespace)` replaces `disconnect_namespace_user`: visitor sockets are disconnected, admin sockets moved (`move_staff_socket`); the connect re-check and the sweep (`moved_sids`) do the same move.
- Tests: unit (role table, scoped SQL for staff, rooms of an admin, sandbox events never to staff rooms, `moved_sids`); contract (holders of `sandbox:use`); API integration: the isolation walk as visitor, admin (with and without a sandbox), dispatcher and viewer against another user's sandbox; an admin's sandbox runs, is kept alive by activity, uses the sandbox fault key and idles out; the reaper never prunes an admin; Socket.IO: sandbox events reach only their owner, staff get the fleet; an admin's socket follows their start and restart without a disconnect.
- UI (frontend, not in #111): show the sandbox controls to admins too; an admin's fleet view now holds their own sandbox's drones next to the fleet, and nothing of other sandboxes.

## Open items carried into the issues

- Whether staff should see sandbox namespaces at all: settled by #111, no. Staff see the fleet outside the sandboxes; an admin also their own sandbox. Whether the audit log should be scoped the same way is open.
- Exact cap values (40 total, 10 per IP per day) once the demo host size is known.
