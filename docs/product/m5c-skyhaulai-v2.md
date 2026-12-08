# M5c · SkyhaulAI v2: free language and time to destination

Status on 2026-12-08: **plan approved by the owner** with the decisions below. Nothing is built.

## Goal and done when

A sandbox owner can talk to SkyhaulAI in free language (rephrasings, typos, Hebrew, follow-ups, "all drones") and gets a correct proposal, a short factual answer or one clarifying question. Every proposal and every drone with a target shows an estimated time to destination.

Done when the nightly Gemini eval passes the agreed bar on the extended set (below), and the time to destination shows in the cases listed here.

## What exists (M5)

- Copilot service, one Gemini call per message (`gemini-3.5-flash-lite`, free tier, 9 requests/min and 300/day), regex rules as fallback, confirmation card with server-side steps (ADR 0022).
- Each message stands alone. Context per drone: flight state, link, armed, battery, plus up to 25 open alerts.
- Actions v1: `fly_to`, `return_home`, `land`, `plan_mission`, `answer`; one to three per message.
- The model instruction is four sentences with no examples.
- One Gemini attempt. A provider error drops to the rules, which answer "Chat understands simple commands only".
- 10 named places in the demo area. Only this catalog supplies coordinates.
- Evals: 40 single-message cases (`tests/evals/cases.json`), fake model in PR CI, real Gemini nightly.

## Why it feels rigid

1. No memory: "now send it home" or "same for drone 2" fails.
2. Thin context: no position, mission, speed or distance, so "which drone is closest to Sarona?" cannot be answered.
3. Few actions and at most three: "send all drones home" fails with more than three drones; no take off, speed, launch or abort.
4. A short instruction with no examples: the small model guesses.
5. One attempt: a Google hiccup turns into a confusing rules reply.
6. Ten places only.

## Design

### A. Conversation memory

- Keep the last 6 turns (user text, reply text, action summary) per owner and sandbox namespace in Redis under `copilot:conv:*`, TTL 15 minutes. A sandbox restart or the new "New chat" button clears it.
- Turns go to Gemini as history. They stay untrusted data: history can name drones and places, but every action is validated against the current snapshot as today.
- Replaces "each message stands alone" in ADR 0022 (ADR update in PR 1).

### B. More facts in the same single call

- The free tier allows 9 calls a minute, so no multi-call agent loop. The server adds facts to the one call instead.
- Per drone: position, altitude, ground speed, target, active mission (name, state, next stop), planned missions by name, battery minutes left (`est_remaining_s`), and per place the distance and time to destination (section H).
- The server computes every number. The model copies numbers, it never calculates.

### C. Actions v2

- New file `contracts/copilot/actions.v2.schema.json` with `schema_version: 2` (ADR 0022 rule for breaking changes). v1 stays for the rules until they move.
- Adds `takeoff`, `set_speed`, `start_mission` (a planned mission by id), `abort_mission`, and `clarify` (one question and up to 4 choices, shown as buttons; a click sends the choice as the next message).
- Up to 10 actions per message, so "all drones home" works for a full sandbox.
- Every write still goes through the confirmation card. Nothing runs without a click.

### D. Instruction

- Explains each action, each flight state and when to clarify instead of guessing.
- About 15 short examples (follow-up, all drones, Hebrew, refusal, clarify).
- Answers are short and in the user's language.

### E. Reliability

- One retry on a timeout or 5xx, only when the global budget still has room.
- On fallback, the reply says "SkyhaulAI is busy, using simple mode" instead of the rules' generic text.

### F. Places

- More landmarks in the demo area, each with Hebrew aliases.
- **Map click (approved 2026-12-08):** a "Pick on map" button in the chat drawer lets the user click a point; the message then carries `map_point` (lat, lon). The server checks it lies inside the demo area (the existing demo-area contract) and exposes it to the model only as the place id `map-pin`. The model still never writes coordinates: they come from the user's click, and the server substitutes them. ADR 0022 changes from "only the catalog supplies coordinates" to "only the catalog or the user's validated click".

### G. Evals first

- Grow `cases.json` from 40 to about 100: rephrasings, typos, Hebrew, multi-turn follow-ups, all-drones, clarify, refusals, time-to-destination questions.
- Report a score per category nightly. Measure today's score first (baseline), then every PR shows its effect.
- Bar for done (approved): 90% overall and no category under 80%.

### H. Time to destination (ETA)

**Where it shows**

| Case | Shows |
|---|---|
| Confirmation card for a flight, a return home or a mission | "About 4 min" per drone; a mission shows each stop and the total |
| Drone panel and Fleet row, drone FLYING or RETURNING with a target | Live time to the target |
| Missions page and panel, ACTIVE mission | Time to the next stop and to the end |
| Chat question ("when will drone 2 arrive?") | The server's number, copied by the model |

**Where it does not show:** LANDED or ARMED with no plan, HOVERING with no target, LANDING (seconds), link LOST ("unknown", the last position is stale), a NACKed command.

**How it is computed**

- Remaining distance: great-circle distance from the current position to the target, plus the legs of the remaining mission stops.
- Speed: the drone's cruise speed (its last `SET_SPEED`, else the simulator default), not the instant ground speed, which is near 0 while it accelerates or turns.
- Fixed phases: climb time when the drone starts on the ground (altitude / 3 m/s climb), descent time when the plan ends with a landing.
- Display: rounded ("under 1 min", "about 4 min"), updated at most every 15 s so it does not jitter; "arriving" under 15 s; hidden when the target clears.
- Late: when the elapsed time passes the first estimate by 50%, show "delayed".

**Battery check**

- On the confirmation card, compare the time to destination plus the way home with the battery's `est_remaining_s`. Above 80% of it, show a warning "Battery may not last the trip". Warn only, the confirm button stays enabled (approved).

**One formula, two languages**

- The fleet API (Python, for chat context and the card) and the web (TypeScript, for live display from socket telemetry) each implement the same small function.
- Shared test vectors in `contracts/eta/cases.json` that both test suites run, so the two cannot drift.
- The fleet API needs cruise speed: add it to the drone state from the last accepted `SET_SPEED` (no new telemetry field).

**Tests (lowest layer that proves it)**

- Unit: the ETA function against the shared vectors, in Python and TypeScript.
- Component: card, drone panel, Fleet row and mission panel render the ETA and the hidden cases.
- Eval: time-to-destination questions in the extended set.
- No new E2E test: the existing chat journey stays as is.

## PR plan

| PR | What | Owner agent |
|---|---|---|
| 1 | ADR 0022 update, actions v2 schema, ETA test vectors, design note | architect |
| 2 | Evals extended to ~100 cases, baseline score recorded | automation |
| 3 | ETA function in the API and web, card, panels and Fleet row, battery warning | backend + frontend |
| 4 | Conversation memory, richer context, new instruction, retry and busy message | backend |
| 5 | v2 actions and the clarify buttons | backend + frontend |
| 6 | More places with Hebrew aliases, map click in the chat | backend + frontend |

PR 3 does not depend on the AI work and can go first after PR 1.

## Owner decisions (2026-12-08)

1. Map click for "fly here": **yes**, validated inside the demo area.
2. Battery check: **warn only**.
3. Eval bar: **90% overall, no category under 80%**.

## Out of scope

- The chat icon and a new platform color (parked by the owner on 2026-12-08).
- Multi-call agent loops and paid model tiers.
- Routing around no-fly areas: the ETA uses straight legs as the simulator flies them.
