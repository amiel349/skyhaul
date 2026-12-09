# 0025 · SkyhaulAI v2: conversation memory, actions v2, map point and time to destination

Status: accepted · 2026-12-08

Amends [ADR 0022](0022-skyhaul-ai-chat.md): messages no longer stand alone, a message may hold up to ten actions, Gemini gets one retry, and a validated map click may supply coordinates besides the place catalog. Plan: [`docs/product/m5c-skyhaulai-v2.md`](../product/m5c-skyhaulai-v2.md).

## Context

Chat feels rigid: "now send it home" fails because each message stands alone, "all drones home" fails beyond three drones, a Google hiccup turns into a confusing rules reply, and only ten named places supply coordinates. Dispatchers also want to know when a drone will arrive. The free tier allows 9 calls a minute, so the fix must stay at one model call per message.

## Decision

**Memory.**
- Copilot keeps the last 6 turns (user text, reply text, a summary of the actions as types and IDs) per owner and sandbox namespace in Redis under `copilot:conv:{user_id}:{namespace}`, with a 15-minute TTL renewed on each write. The owner and namespace come from the verified caller and the fleet API, never from the request body.
- One Redis transaction appends the turn, trims the list to 6 and sets the TTL, so two tabs writing at once cannot leave more than 6 turns or a key without a TTL. Turns are stored in the order replies finish. Each turn is whole, so the order between two parallel messages does not matter.
- `DELETE /conversation` (New chat) deletes the key and is idempotent. A sandbox restart gets a new namespace, so the old key is never read again and expires.
- Only messages eligible for Gemini are remembered and only Gemini reads history, so history never holds text the user did not agree to send to Google. The rules parser ignores it.
- History is untrusted data, like names and alerts. It goes to the model as earlier turns, never inside the instruction. It can name drones and places, but every action is still checked against the current snapshot: the drone is in the sandbox now, the place is in the catalog now, a mission is the sandbox's own. Proposals are never stored in memory. Confirm still takes only the proposal ID.

**Actions v2** ([`actions.v2.schema.json`](../../contracts/copilot/actions.v2.schema.json), `schema_version` 2).
- Adds `takeoff`, `set_speed` (the SET_SPEED bounds), `start_mission` and `abort_mission` (by mission ID, checked against the sandbox's missions), and `clarify` (one question, 2 to 4 choices). `fly_to`, `return_home`, `land`, `plan_mission` and `answer` keep their v1 shape.
- One to ten actions, so "all drones home" works for a full sandbox (10 drones).
- `clarify` must be the only action besides answers. A document that mixes it with a write action is invalid output. A click on a choice sends its text as an ordinary next message.
- The model writes v2. The rules parser keeps writing v1 until it moves. v1 is a subset of v2 in meaning, so the server plans both the same way.
- Every write still goes through the confirmation card. Nothing runs without a click.
- The Gemini conversion stays as in ADR 0022 (oneOf to anyOf, const to enum). Each variant has its own `type` value, so the branches stay disjoint. v2 uses only the keywords v1 uses plus `description`, `minimum`, `maximum` and `maxLength`, all in Gemini's documented schema subset. Gemini gets no `maxItems`: it rejected the 10-action cap as "too many states for serving" (HTTP 400, found by the real-model eval after #194). The validator enforces every array cap on the reply, and the instruction names them. Do not add `maxItems` back to the schema sent to Gemini.

**Retry.**
- One retry after a timeout, a connection error or a 5xx. No retry after 429, invalid output or an incomplete answer, since a second call would not help.
- The retry takes a second slot from the global Gemini budget with the same atomic Redis reservation. With no slot left, the rules answer. The visitor budget is charged once per message.
- A Gemini call has no side effects (`store: false`, no fleet writes before confirm), so retrying is safe. The worst case is two 8-second attempts.
- When chat falls back to the rules, the reply says "SkyhaulAI is busy, using simple mode".

**Coordinates come only from the place catalog or the user's validated map click.**
- A message may carry `map_point` (lat, lon). The server accepts it only inside the demo area ([`demo-area.v1.json`](../../contracts/geo/demo-area.v1.json), bounds inclusive) and answers 422 otherwise.
- The model sees the point only as the place `map-pin`, and only in the message that carries it. Without a valid `map_point`, `map-pin` is an unknown place like any other. The catalog never uses the ID `map-pin`.
- The model never writes coordinates: no action has a coordinate field. The server puts in the clicked coordinates when it plans the steps.
- A follow-up such as "go there again" needs a new click. Memory keeps `map-pin`, not the point.

**Time to destination.**
- One formula, defined in [`contracts/eta/README.md`](../../contracts/eta/README.md): haversine legs at the drone's cruise speed (its last accepted SET_SPEED, else 10 m/s), plus a climb at 3 m/s when the drone starts on the ground and a descent at 2 m/s when the plan ends with a landing. Results are rounded half up to whole seconds. No estimate while the link is lost, while landing, or with no target.
- The source of truth is the vector file [`contracts/eta/cases.json`](../../contracts/eta/cases.json). The Python and TypeScript functions each run every case with a tolerance of ±1 s. A rule change starts with the vectors.
- The Python function is a single module that both the fleet API and Copilot import (Copilot builds the card). The TypeScript one is in the web app and works from socket telemetry.
- The fleet API adds the cruise speed to the drone's live state from the last accepted SET_SPEED. The drone protocol stays the same.
- The card shows `eta_s` and `stop_eta_s` per step. Both fields are optional and never null: absent means no estimate.
- **Battery check:** when the trip plus the way home exceeds 80% of `est_remaining_s`, the proposal carries a plain-text `warning`. It only warns: Confirm stays enabled.

**Copilot HTTP contract.** All changes are additive and optional (`map_point`, `clarify`, `eta_s`, `stop_eta_s`, `warning`, `DELETE /conversation`), so the v1 contract file stays and current clients keep working.

## Consequences

- Follow-ups and "all drones" work without extra model calls. A turn costs a few Redis commands under the existing `copilot:*` user.
- An attacker who controls earlier text (their own messages, drone names) can only steer the model inside the same validated action set, as before.
- A retry can double Gemini spend during an outage. The global budget caps it.
- The estimate errs late: the simulator climbs while it flies the first leg and measures on a flat earth (about 0.1% longer). Both are listed in the ETA README.
- The new actions need new `Step.operation` values (adding enum values) and their confirm rules. They land with the PR that plans those actions, together with the server.
- The fleet API contract gains a cruise speed field in the PR that implements it, because `make openapi-check` compares the server with the contract.

## Alternatives considered

- **History sent by the browser with each message:** no Redis state, but larger requests, and "New chat" would mean nothing on the server. History is untrusted either way.
- **A multi-call agent loop** (look up, then act): more flexible, but 9 calls a minute allows about one user.
- **Letting the model write coordinates inside the demo area:** a bounds check stops far-off points, but not a wrong point inside the area. A click is the user's own choice.
- **ETA from instant ground speed:** close to 0 while the drone speeds up or turns, so the number jumps.
- **Sharing one generated ETA implementation:** no code generator covers both languages for a ten-line function. Shared vectors are cheaper and catch drift.
- **Nullable `eta_s`:** two ways to say "no estimate". Absent is enough, and matches ADR 0005.
- **Battery check that blocks confirm:** `est_remaining_s` is a level-flight estimate. The owner chose a warning only.
