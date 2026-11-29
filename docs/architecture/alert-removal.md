# Alert removal: implementation plan

Decision and reasons: [ADR 0020](../adr/0020-alert-removal.md). Contract: `DELETE /alerts/{alert_id}`, `POST /alerts/remove`, `?severity=` on `GET /alerts`, the `alert.removed` event and `x-role-permissions` in [`contracts/openapi/fleet-api.v1.json`](../../contracts/openapi/fleet-api.v1.json); golden bodies in `contracts/examples/api/AlertRemove*`, `AlertRemovedEvent` and `Error/valid/alerts-changed.json`.

## Order of work and where the contract lives

The contract, its examples, contract tests and regenerated TS types are on branch `feat/alert-removal-contract` (commit 8cd0768). They do not land with this design PR, because `make openapi-check` fails until the API implements them (new paths, changed `GET /alerts` parameters, new `x-socketio` event, new `x-role-permissions`). `pnpm typecheck` stays green on that branch.

1. **This PR:** ADR 0020, the threat-model rows, this plan (docs only).
2. **Backend PR (#69):** starts from `feat/alert-removal-contract`.
3. **Frontend PR (#70):** after or in parallel with #69, against the contract, with fake endpoints.

## Services touched

`fleet_core` (model, migration, shared helper), `api` (routes, permission, events, rooms), `ingestor` (LINK_LOST clear publishes only for rows that are not removed), `web`. Not the simulator, not the drone message contracts (no `schema_version` change).

## Backend (#69)

- **Migration** `alert_removal` (next free number; ADR 0019's `0007_namespaces` is not merged, so whichever lands second renumbers): `alerts.deleted_at timestamptz null`, `alerts.deleted_by uuid null references users`. Replace `ix_alerts_cleared_at_raised_at` with the same columns `WHERE deleted_at IS NULL`, and add `(drone_id, raised_at DESC, id DESC) WHERE deleted_at IS NULL` for the drone filter. Existing rows stay visible (null). The API already has UPDATE on `alerts` (0005).
- **One helper** `live_alerts()` in `skyhaul_fleet_core` (`select(Alert).where(Alert.deleted_at.is_(None))`), used by list, ack and every later alert read (copilot tools included). DELETE is the only reader of removed rows.
- **Permission** `ALERT_REMOVE = "alert:remove"` for dispatcher and admin; `SPEC_OPTIONS` gets `x-role-permissions` built from `ROLE_PERMISSIONS` (sorted the contract's way) and `alert.removed` in `x-socketio`, so `make openapi-check` proves the table.
- **`GET /alerts`:** `severity` validated against `AlertSeverity` (400 otherwise), ANDed with `open`, `drone_id` and the cursor. A cursor taken before a removal keeps working: keyset pagination on `(raised_at, id)` does not depend on the removed row.
- **`DELETE /alerts/{id}`:** conditional `UPDATE ... WHERE id = :id AND deleted_at IS NULL RETURNING id`. A row: audit `alert.remove`, commit, push `alert.removed {ids: [id]}`. No row: `SELECT 1` by id (removed included) gives 204 or 404.
- **`POST /alerts/remove`:** validate the body (422 for the `all` rules). Select ids of `live_alerts()` plus the filter, ordered `raised_at DESC, id DESC`, `LIMIT 501 FOR UPDATE`. `capped = len > 500`; keep the first 500. Dry run: the same select without `FOR UPDATE`, return `{matched, capped}`. If `expected` is given and differs: 409 `alerts_changed`, roll back. Else `UPDATE ... WHERE id = ANY(:ids)`, audit `alert.remove_bulk {count, capped, filter}` if count > 0, commit, push one `alert.removed`. Rate limit 20/min per user on this route (dry runs included); DELETE keeps the default 300/min.
- **Ack:** look up through `live_alerts()`, so a removed alert is 404.
- **Ingestor:** `clear_link_lost` keeps updating removed rows (frees the index slot), but `RETURNING` only rows with `deleted_at IS NULL` feed `alert.updated`. `open_link_lost` keeps including removed rows, so a restarted watchdog still knows the drone is lost. `raise_link_lost` and `insert_alerts` are unchanged.
- **Rooms:** `EVENT_ROOMS["alert.removed"] = (FLEET_ROOM,)`.
- **Tests** as listed in #69. The two concurrency criteria (two DELETEs, one audit and one event; bulk against a concurrent insert) need real Postgres: one Testcontainers test each.

## Frontend (#70)

- Store: `remove(id)`, `removeMatching(filter, expected)`, `dryRun(filter)`; `applyRemoved(ids)` from both the response and the event; a tombstone set (cleared by `reset()` with the epoch) that `applyUpdate` checks first, so a late `alert.raised` or `alert.updated` never brings a row back.
- Bulk dialog: open with a dry run of the dialog's own frozen filter; show `matched` (when `capped`, say that only the newest 500 go and more remain); confirm sends the same filter with `expected: matched`; on 409 `alerts_changed` re-run the dry run and ask again. Filters changing while the dialog is open do not change what it confirms.
- Severity filter can now go to the server (`?severity=`) instead of filtering client-side.
- On socket reconnect, a refetch with the current filters should also drop held rows the answer no longer contains, so a missed `alert.removed` heals without a reload (today only open rows are reconciled).

## For #82 (namespace scoping, ADR 0019)

- `DELETE /alerts/{id}` must look up through `scoped()` **including removed rows**: B's alert, removed or not, is 404 for A. Order: `scoped()` first, then the removed check.
- `POST /alerts/remove` must apply `scoped()` before the filter, cap and `expected`, so A's `all: true` means all of A's alerts; the route walk needs a fixture entry for both new paths (A's bulk removal leaves B's alerts untouched and its counts never include B's).
- `alert.removed` carries no drone id. The fan-out must route it by namespace: the API emits one event per namespace (a visitor's call has one; a staff bulk call can span several) with an explicit `namespace` field (additive), routed to `ns:<namespace>` and `all`.
- Audit `alert.remove_bulk` should record the namespace for visitor calls.
- Visitors get `alert:remove` inside their namespace (ADR 0019 amended); add `visitor` to `x-role-permissions` with the role.

## Open questions

1. `#69` mentions `GET /alerts/{id}` returning 404 after removal; that path does not exist. I left it out; the criterion is met by the list and ack.
2. Is the count-based `expected` guard enough, or should a bulk confirm also send the ids the dialog showed? ADR 0020 records the trade-off.
