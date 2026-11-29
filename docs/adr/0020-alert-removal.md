# 0020 · Alert removal

Status: accepted · 2026-11-29

Amends [ADR 0011](0011-auth-and-roles.md) (new permission `alert:remove`) and [ADR 0014](0014-realtime-push.md) (new event `alert.removed`). Implementation plan: [`docs/architecture/alert-removal.md`](../architecture/alert-removal.md). Issues #68 (contract), #69 (API), #70 (UI).

## Context

Dispatchers want to take alerts they no longer need out of the list, one at a time or all that match the current filters, and every dispatcher must see the same list. The alert list is also an operational record: who acknowledged what, and when. Alerts come from two writers: the ingestor (drone ALERT messages, deduplicated by `msg_id`, and the derived LINK_LOST, kept to one open row per drone by a partial unique index) and the API (ack). Pushes are best-effort and REST is the source of truth (ADR 0014).

## Decision

- **Removal is shared and soft.** `alerts` gets `deleted_at` and `deleted_by` (user FK). A removed row is never returned by any endpoint, never counted, and never pushed again. There is no per-user hiding, no undo and no hard delete. The `Alert` schema does not change.
- **`alert:remove`** belongs to dispatcher and admin, not viewer. The contract now carries the whole role table (`x-role-permissions`) and a `Permission` enum; `make openapi-check` compares it with the server's `ROLE_PERMISSIONS`, so the two cannot drift.
- **`DELETE /alerts/{id}` answers 204 whenever the alert is removed after the call**, including when it already was. One conditional update (`... SET deleted_at = now() WHERE id = :id AND deleted_at IS NULL RETURNING id`) decides who removed it: the Postgres row lock plus the READ COMMITTED re-check means exactly one caller gets the row back, and only that caller writes the audit entry and sends `alert.removed`. 404 means the id never existed. Ack of a removed alert is 404.
- **`POST /alerts/remove` removes by filter** `{drone_id?, severity?, open?}`, all fields ANDed, the same meaning as `GET /alerts`. An empty filter means every alert and must say `all: true`; `all: true` with a filter is a 422. Both rules are in the schema.
- **Cap: 500 per call, newest first** (the list order). `capped: true` says more remain. The cap bounds the transaction, the audit entry and the event (`ids` has at most 500 items).
- **Dry run and `expected`.** `dry_run: true` returns `{matched, capped}` and changes nothing (no audit, no event). The UI passes the confirmed count back as `expected`. The removal selects the candidate ids `FOR UPDATE`, compares their number with `expected`, and on a difference removes nothing and answers 409 `alerts_changed`. Otherwise it updates exactly those locked ids. Guarantee: every removed alert matches the confirmed filter, the count equals the confirmed count, and an alert inserted after the select is never removed by that call. It does not guarantee the same ids: one alert removed by someone else plus one new match keeps the count. That is the price of filter-based removal.
- **Nothing removed, nothing written:** `removed: 0` writes no audit entry and sends no event.
- **Audit:** `alert.remove` (target alert id, `data: {drone_id, code}`, as `alert.ack`) and `alert.remove_bulk` (no target, `data: {count, capped, filter}` with only the given filter fields, or `{all: true}`). Never the message text. The removed ids of a bulk call are recoverable from the rows: same `deleted_by`, same `deleted_at` (one transaction, one `now()`).
- **Removed rows are frozen for the outside world, not for the ingestor.** The ingestor's LINK_LOST clear still sets `cleared_at` on a removed row, which frees the partial unique index slot, but publishes `alert.updated` only for rows that are not removed. The index stays as it is. So a link that comes back and is lost again raises a **new** alert. The same continuous outage does not raise a second one: the dispatcher removed that episode. A drone ALERT is a new row per `msg_id`; a redelivered message keeps its `msg_id` and stays deduplicated, so a removed drone alert never comes back.
- **`alert.removed {ids}`** goes to the `fleet` room (every role holds `alert:read`), pushed after commit, best-effort like ack.
- **The UI keeps removed ids as tombstones** for the session and ignores any later `alert.raised` or `alert.updated` for them. Alert ids are UUIDs and never reused, so this is safe. It is needed because two processes publish: an ingestor clear committed before a removal can still publish its `alert.updated` after `alert.removed`.

## Consequences

- The alert history stays complete for review; storage grows as before (no retention job yet).
- Every alert query in the API must exclude removed rows. One helper does it (see the plan); ADR 0019's `scoped()` must still see removed rows for DELETE, so a foreign namespace's removed alert is 404 there too.
- A missed `alert.removed` (socket down, Redis down) leaves a row on that screen until the next refetch; REST is correct at once.
- 404 versus 204 tells a caller whether a removed id once existed. Within one organization there is nobody to hide that from; under ADR 0019 scoping makes foreign ids 404 anyway.

## Alternatives considered

- Hard delete: simplest, but loses the record, makes a repeated DELETE a 404, and lets a redelivered ALERT message come back as a fresh row.
- Hide per user: everybody keeps their own list, but the story asks for one shared list, and it needs a join table that grows with users times alerts.
- Remove by an id list from the UI: removes exactly what was shown, but the table loads only one page, so "everything matching" would need many calls; the cap and `expected` give a bounded, checked filter removal instead.
- A `raised_before` bound instead of `expected`: `raised_at` comes from the drone clock and a delayed message can carry an old time, so it does not bound what was inserted later.
- Skipping removed rows in the ingestor's clear: the removed row would keep its index slot forever and the drone could never raise LINK_LOST again. Adding `deleted_at IS NULL` to the index instead would weaken the guarantee the index gives today (a second watchdog or a restart inserts nothing for the same outage): after a removal it would insert again.
- Clearing an open alert when it is removed: mixes up "the drone recovered" with "a dispatcher removed it".
