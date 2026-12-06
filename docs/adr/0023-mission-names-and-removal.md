# 0023 · Mission names and removal

Status: accepted · 2026-12-06

Amends [ADR 0011](0011-auth-and-roles.md) (new permission `mission:remove`) and [ADR 0014](0014-realtime-push.md) (new event `mission.removed`). Follows the pattern of [ADR 0020](0020-alert-removal.md). Plan: [`docs/product/m5b-console-v2.md`](../product/m5b-console-v2.md).

## Context

Dispatchers want to name a mission, rename it later and take missions they no longer need out of the list. A mission is also an operational record (events, commands, audit), and one drone may have only one live mission.

## Decision

- **`missions.name`** is optional: 1 to 80 characters as sent (the ends are trimmed before it is stored), plain text. A name is refused (422 `validation_failed`) when it holds a control, zero-width or bidi character or a line or paragraph separator (Unicode categories C*, Zl, Zp), or when only spaces and blank-looking characters (U+2800) remain after trimming. `null` means no name; the UI computes a title. The name is set on `POST /missions` and changed with `PATCH /missions/{id}` (`{"name": string | null}`) in any state of a mission that is not removed.
- **Rename** writes a mission event of kind `renamed`, an audit entry `mission.rename` and pushes `mission.updated`. Renaming to the current name changes nothing and writes nothing. It needs `mission:write`.
- **Removal is soft.** `missions` gets `deleted_at` and `deleted_by`. `DELETE /missions/{id}` is allowed for PLANNED, COMPLETED, ABORTED, FAILED and CANCELLED. A DISPATCHING or ACTIVE mission is 409 `mission_live`: abort it first. A removed, missing or foreign mission is 404 (so deleting twice is 404, unlike alerts). A removed mission is never returned by list, get, events or any write, and keeps its events and commands.
- **One compare-and-set decides** (`UPDATE ... WHERE id AND deleted_at IS NULL AND state IN (removable) RETURNING`): of a delete racing a start, a cancel or another delete, one caller wins, and only that caller writes `mission.remove` and pushes `mission.removed {id, drone_id}`. `cas_update` also requires `deleted_at IS NULL`, so a start that arrives after a removal moves nothing.
- **`mission:remove`** belongs to dispatcher, visitor (inside their own namespace) and admin, not viewer. Owner decision of 2026-12-06: not limited to the creator. It is in the contract's `x-role-permissions`.
- **`mission.removed`** is routed by the drone, like `mission.updated`.
- **Writes are rate limited like cancel:** rename and delete count in the sandbox's 20 mission writes a minute (ADR 0019), because each writes an event or an audit row.
- **A start or cancel that loses to a removal is 404**, not the stale 409 of the state it read before: the transition is read again after the compare-and-set fails. A delete that finds the mission left a live state meanwhile is tried once more.
- **Idempotency keys:** a retried `POST /missions` with the key of a removed mission is 409 `idempotency_key_reused`, because the key's mission no longer exists for the caller. It does not create a second mission under that key.
- **Push order:** pushes are after commit and best-effort, so a `mission.updated` from a rename can arrive after `mission.removed`. The UI keeps removed mission ids as tombstones for the session and ignores a later update for them, as it does for alerts (ADR 0020).

## Consequences

- Every mission read must exclude removed rows: `live_missions()` and `scoped_live_missions()` are the one place. The live-drone unique index needs no change because a removed mission is never DISPATCHING or ACTIVE.
- The Copilot reads missions through the API, so removed missions are hidden from it.
- A missed `mission.removed` leaves a row on that screen until the next refetch; REST is correct at once.

## Alternatives considered

- Hard delete: loses the record and breaks the mission events and command history that point at it.
- Delete allowed in any state: a live drone would keep flying a mission nobody can see.
- Idempotent 204 for a second delete (as alerts): a mission has a live state and a rename, so telling "already removed" from "never existed" adds nothing; 404 is simpler and consistent with rename and get.
