# 0023 · Mission names and removal

Status: accepted · 2026-12-06

Amends [ADR 0011](0011-auth-and-roles.md) (new permission `mission:remove`) and [ADR 0014](0014-realtime-push.md) (new event `mission.removed`). Follows the pattern of [ADR 0020](0020-alert-removal.md). Plan: [`docs/product/m5b-console-v2.md`](../product/m5b-console-v2.md).

## Context

Dispatchers want to name a mission, rename it later and take missions they no longer need out of the list. A mission is also an operational record (events, commands, audit), and one drone may have only one live mission.

## Decision

- **`missions.name`** is optional: 1 to 80 characters after trimming, plain text, no control characters. A name that is empty after trimming, or holds a control character, is 422 `validation_failed`. `null` means no name; the UI computes a title. The name is set on `POST /missions` and changed with `PATCH /missions/{id}` (`{"name": string | null}`) in any state of a mission that is not removed.
- **Rename** writes a mission event of kind `renamed`, an audit entry `mission.rename` and pushes `mission.updated`. Renaming to the current name changes nothing and writes nothing. It needs `mission:write`.
- **Removal is soft.** `missions` gets `deleted_at` and `deleted_by`. `DELETE /missions/{id}` is allowed for PLANNED, COMPLETED, ABORTED, FAILED and CANCELLED. A DISPATCHING or ACTIVE mission is 409 `mission_live`: abort it first. A removed, missing or foreign mission is 404 (so deleting twice is 404, unlike alerts). A removed mission is never returned by list, get, events or any write, and keeps its events and commands.
- **One compare-and-set decides** (`UPDATE ... WHERE id AND deleted_at IS NULL AND state IN (removable) RETURNING`): of a delete racing a start, a cancel or another delete, one caller wins, and only that caller writes `mission.remove` and pushes `mission.removed {id, drone_id}`. `cas_update` also requires `deleted_at IS NULL`, so a start that arrives after a removal moves nothing.
- **`mission:remove`** belongs to dispatcher, visitor (inside their own namespace) and admin, not viewer. Owner decision of 2026-12-06: not limited to the creator. It is in the contract's `x-role-permissions`.
- **`mission.removed`** is routed by the drone, like `mission.updated`.

## Consequences

- Every mission read must exclude removed rows: `live_missions()` and `scoped_live_missions()` are the one place. The live-drone unique index needs no change because a removed mission is never DISPATCHING or ACTIVE.
- The Copilot reads missions through the API, so removed missions are hidden from it.
- A missed `mission.removed` leaves a row on that screen until the next refetch; REST is correct at once.

## Alternatives considered

- Hard delete: loses the record and breaks the mission events and command history that point at it.
- Delete allowed in any state: a live drone would keep flying a mission nobody can see.
- Idempotent 204 for a second delete (as alerts): a mission has a live state and a rename, so telling "already removed" from "never existed" adds nothing; 404 is simpler and consistent with rename and get.
