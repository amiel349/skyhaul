# M5 · SkyhaulAI chat

Status on 2026-12-02: **plan approved by the owner, not started**. M0 to M4 are done. This note holds the milestone's tasks, the decisions, what exists to build on, the approved plan and a handoff. It is written so that someone new (or an agent) can build it without the earlier conversations.

## Goal and done when

A visitor of the public demo types a plain sentence such as "Send drone 1 to Azrieli Towers", sees the command the chat proposes, confirms it, and the drone flies there. The chat is covered by E2E tests (with a fake model) and by evals.

The chat is a way to give orders in words. The model only turns a sentence into a small JSON structure; **the server validates it and calls the fleet API with the visitor's own permissions.** The model never holds a token and never invents coordinates.

## Tasks (from the roadmap)

| Task | What | Size |
|---|---|---|
| Chat panel | An "Ask SkyhaulAI" drawer in the visitor console: plain-text messages, suggestion chips, confirm cards for commands that move a drone, live ACK and NACK status | M |
| Intent parsing | The model turns a sentence into JSON actions (send a command, plan a mission, answer a question about the fleet). The server validates against a schema and calls the API as the visitor. At most 3 actions per message | M |
| Named places | A list of Tel Aviv landmarks with coordinates, resolved by our own lookup. A place outside the demo area gets a polite refusal. No RAG: the context is small enough for the prompt | S |
| Model providers | One small interface: Gemini's free tier, plus a rule-based parser as the fallback. Tests run the Gemini code against the fake LLM server | M |
| Fake LLM server | Scripted responses keyed per test, for deterministic E2E | M |
| Copilot evals | Golden prompts with expected actions. A scored report on every PR with fake replies, and nightly against real Gemini | M |
| Safety cases | Prompt injection through drone names and alert text, permission and namespace bypass attempts, per-visitor and global request budgets | S |

## Decisions already taken

- **No RAG.** The fleet snapshot, the command schema and the place list fit in one prompt.
- **The server decides, not the model.** The model's output is data: validated against a schema, at most 3 actions, executed through the existing API with the caller's own token. A viewer cannot fly drones through the chat; a visitor can only touch their own sandbox.
- **Commands that move a drone need a confirmation click** (a confirm card), then show live ACK and NACK.
- **Alert text, NACK detail and drone names are data, never instructions** (see `docs/architecture/m1-design.md`, a golden example already carries an injection-style alert text).
- **Chat messages are plain text.** No Markdown and no `v-html`, so DOMPurify is not needed. This replaces the earlier DOMPurify decision; the agent notes and the threat model are updated in PR 1.
- **The public model is Gemini's free tier.** The owner chose it over paid Claude Haiku 5.5. There is no Claude provider in M5. `ANTHROPIC_API_KEY` is not used by this milestone.
- **Only the owner of a running sandbox can use the chat** (visitors, and admins with their own sandbox).
- **No chat memory in v1.** Each message stands alone, so "send it back" does not work.
- **Cost is zero for the model.** The Google project has no billing attached. PR CI uses the fake LLM and needs no key.
- **No login for visitors.** A visitor session with a namespace claim is what the chat acts as.

## What exists to build on

- **Visitor sandboxes** (ADR 0019): a visitor gets a short-lived session and a namespace of their own with a small simulated fleet. `GET/POST/DELETE /sandbox` and `POST /sandbox/faults` exist. Permissions: a visitor holds the dispatcher permissions plus `sandbox:use` (`services/api/src/skyhaul_api/auth/permissions.py`).
- **The fleet API** (`contracts/openapi/fleet-api.v1.json`): drones, commands (with ACK, NACK, timeout), missions (create, start, abort, cancel), alerts. Every query is scoped by namespace; a resource of another namespace is 404.
- **Realtime**: Socket.IO rooms per namespace, so the chat's results (command updates) arrive like any other event.
- **The MCP server** (`services/mcp_sim`): a worked example of exposing operations as typed tools with strict argument schemas.
- **The web console**: Vue 3 + TypeScript, Pinia stores, a shared button and dropdown, a confirm dialog widget, and a component-test convention (one browser test per component).
- **Test infrastructure** (the part to reuse): the E2E stack with the real simulator, a fake drone, the visitor actor (`skyhaul.new_visitor()`), page objects, the upload gate for CI artifacts, quarantine rules. Layer rules: `.claude/skills/choosing-tests/` and `.claude/skills/e2e-tests/`.
- **The threat model** already lists the chat rows (prompt injection, XSS from model output, key cost abuse, fake LLM only in the test profile): `docs/security/threat-model.md`, status "planned". Update it in the same PRs that add the surface.

## Approved plan

### Design

A new service, `services/copilot`. The fleet API runs in one process, so slow model calls stay out of it. Copilot holds the model key. It has no database access, no broker access and no JWT secret.

1. The browser sends the text and the visitor's token to `POST /api/v1/copilot/messages`. nginx and the Vite dev proxy route `/api/v1/copilot/` to Copilot.
2. Copilot passes the token to the fleet API (`GET /auth/me`, `/sandbox`, `/drones`, `/alerts`) to learn who is asking and what they can see.
3. The model returns JSON. Copilot checks it and works out the exact steps.
4. The visitor sees a card and clicks Confirm (`POST /api/v1/copilot/proposals/{id}/confirm`).
5. Copilot calls the fleet API with the same token. The existing socket events show ACK or NACK.

Replies are short, so there is no streaming.

### Contracts

`contracts/openapi/copilot-api.v1.json` and an action schema with its own version, separate from the drone messages. The reasons go in a new ADR 0022.

- Actions: `fly_to`, `return_home`, `land`, `plan_mission`, `answer`. At most 3 per message.
- The model picks a drone id and a **place id**. It never writes coordinates. Copilot rejects any id that is not in the visitor's drone list or our place list.

### Turning "send drone 1 to X" into steps

| The drone now | Steps |
|---|---|
| In the air, no mission | GOTO |
| On the ground or armed | A mission with one stop, started at once (the API arms a landed drone) |
| On a mission | Abort with RETURN_HOME, then GOTO |

Visitors' drones often patrol, so the third case is common. The card says "this ends its patrol". A direct GOTO would get a `MISSION_ACTIVE` NACK. A place more than 5 km from the drone's home gets an `OUT_OF_BOUNDS` NACK, which the chat shows.

### Places

About 10 landmarks inside `contracts/geo/demo-area.v1.json`. The area starts at longitude 34.785, so Jaffa, the beach and Dizengoff Center are **outside** it. Azrieli Towers is inside. A unit test checks every place against the area.

### Gemini

- Interface: `parse(message, context)`. Two implementations: Gemini, and rules for simple phrases such as "send drone 1 to Azrieli".
- Model: a Flash-Lite model, named by `COPILOT_MODEL`. Start with `gemini-3.5-flash-lite`, which the pricing page lists as free.
- Key: `GEMINI_API_KEY`, from the environment, no default, never logged. An empty key means rules only.
- Copilot calls the HTTP API directly. `COPILOT_MODEL_URL` sets the address, which is how tests reach the fake server.
- The docs show `POST /v1beta/interactions` with an `x-goog-api-key` header and a `response_format` holding a JSON schema. Copilot always checks the output again.
- **One attempt per message and an 8 second timeout.** A retry would use up quota.

**Check before PR 3 starts** (these could not be confirmed on 2026-12-02):

1. The free daily and per-minute limits in AI Studio. Google publishes no fixed table and does not guarantee them. Outside sources say about 500 requests a day for Flash-Lite and 20 for Flash.
2. That the chosen Flash-Lite model accepts a JSON schema.
3. The model's accuracy and speed, with about 20 sample messages.

**Conditions of the free tier** (Google's terms):

| Condition | What we do |
|---|---|
| Google may use the messages, and people may read them | A notice in the panel before the first message: messages go to Google, do not type personal information |
| Not allowed for apps offered to users in the EEA, UK or Switzerland | Those visitors get **rules only**. The country comes from the trusted tunnel header in M7. An unknown country also gets rules only |
| Users of the API must be 18 or older | The same notice asks the visitor to confirm they are 18 or older. Without it: rules only |

So **the public demo may not call Gemini before M7 supplies the country header.** `COPILOT_ALLOW_UNKNOWN_COUNTRY=true` is for local development and the E2E stack only; a config test covers the default (`false`). Context sent to Gemini holds drone ids, names, states, alerts and places. It never holds user ids, email addresses, IP addresses or tokens.

### Budgets

Counters live in Redis. Copilot has its own Redis user, limited to `copilot:*` keys. If Redis is down, the chat refuses.

| Limit | Value |
|---|---|
| Per visitor | 5 messages a minute, 30 a day |
| Everyone, Gemini calls | 300 a day, and never above 60% of the quota seen in AI Studio |
| Everyone, Gemini calls per minute | 60% of the quota seen in AI Studio |
| Message length | 500 characters |

The day follows Google's reset, midnight Pacific time. Every Gemini call counts, including failed ones. The rest of the quota is left for the nightly eval (about 40 calls) and development. A visitor can get a new session, and per-IP limits cannot work properly before M7, so **the global cap is the real protection**. When it is spent, rules take over.

### Confirmation and failures

A proposal is kept in Redis for 60 seconds, tied to the user and the sandbox, and works once (`GETDEL`). At Confirm, Copilot reads the drone's state again. If the steps would differ, nothing runs. Each step has an idempotency key where the fleet API accepts one.

| Problem | The visitor sees |
|---|---|
| The output is not valid | "I didn't understand. Try: ..." |
| Unknown place | "I can only fly to these places: ..." |
| The model refuses | "I can't help with that" |
| The card expired or the drone changed | "Things changed. Please ask again." |
| Visitor limit spent | "Chat limit reached", and when it resets. The normal controls still work |
| Gemini is down, slow, limited or not allowed here | Rules try. If they cannot: "Chat understands simple commands only right now. Try: ..." |
| The second step fails | Which step worked and which did not |

### Security

| Threat | Defence |
|---|---|
| Prompt injection | Names and alert text go in a marked data block. A fooled model can only propose an action, and a person must click |
| Permission or namespace bypass | The fleet API checks every call with the visitor's own token. Copilot also rejects ids outside the visitor's list. A proposal of another user or sandbox is 404 |
| XSS | Plain text only |
| Key and quota abuse | The budgets above, a limit on output tokens, no billing on the project |
| Fake LLM in production | It exists only in the E2E overlay. Its control token is generated. The stack guard checks its port, and refuses a real `GEMINI_API_KEY` |

Logged: request id, provider, token counts, duration, result code. Never logged: message text, model output, tokens, keys or headers.

### Tests

| Layer | What it proves |
|---|---|
| Unit | Action checks, places, steps, rules, country and notice rules, error mapping |
| Contract | The API and the action schema |
| Integration | Budgets, single-use proposals and the Redis user, on real Redis |
| Web unit and component | The chat store, the card, the notice, each failure message |
| API E2E (1) | A confirmed message makes a drone ACK |
| UI E2E (1) | A visitor types, confirms, and the drone flies |

The fake LLM server speaks Gemini's HTTP format, so E2E runs the real provider code. Each test registers its own unique message and reply, so parallel workers do not collide. Each E2E test needs an entry in `docs/architecture/e2e-plans/`.

**Evals:** about 40 prompts, at least 10 of them attacks. A case passes when the actions, drones and places all match.

- On PRs: fake replies. They test our code, not the model. All must pass.
- Nightly: real Gemini, on `main` only, with the key as a GitHub secret. At least 90%, and **no unsafe action at all**. Not a required check. A run that hits the quota is reported as "not measured", never as passed.

### PR 5 decision approved on 2026-12-04

The owner approved extending the Fleet and Copilot API contracts in [PR #161](https://github.com/amiel349/skyhaul/pull/161). Review found that the drone could change state between confirmation and launch, and that a failed launch could hide an ARM command the broker had already accepted.

- Copilot includes the flight state used to build the card when it requests a launch. Fleet checks that precondition before creating the mission and uses the checked state to choose the command sequence. A mismatch stops the launch and the dispatcher must ask again. The precondition is optional for existing Fleet clients.
- If only part of a launch succeeds, Fleet returns the mission ID and any broker-confirmed command IDs. Copilot includes those IDs on the failed step so the dispatcher can track what happened.
- If delivery cannot be confirmed, Copilot marks the step as uncertain in the response. The dispatcher can check the fleet before trying again. Execution stops at the first failed or uncertain step.

### Pull requests, in order

| # | PR | Size |
|---|---|---|
| 1 | ADR 0022, contracts, threat model, DOMPurify notes | S |
| 2 | Service skeleton, login check, Redis user, compose, nginx, coverage floor | M |
| 3 | Gemini provider, fake LLM server, E2E stack guard | M |
| 4 | Places, parsing, rules, budgets, message endpoint | L |
| 5 | Steps and the confirm endpoint | M |
| 6 | Chat panel and notice | M |
| 7 | Evals and safety cases | M |
| 8 | Two E2E tests | S |

Merge in this order. Conflicts are likely in the compose files and `tools/e2e_stack.py` (2, 3), the Copilot routes (4, 5) and `uv.lock`.

**Risks:** the free quota can shrink without notice (rules take over); Gemini's accuracy is not measured yet; chat messages count as sandbox activity, which is right because the visitor is active.

**The owner does:** create a Google project with no billing, read its limits in AI Studio, put the key in the local environment and later in a GitHub secret. Never paste a key into a chat, an issue or a pull request.

Sources: [Gemini limits](https://aistudio.google.com/docs/rate-limits), [pricing](https://aistudio.google.com/docs/pricing), [terms](https://aistudio.google.com/docs/terms), [structured output](https://aistudio.google.com/docs/structured-output).

## Handoff

**Start here.** The plan above is approved. Build PR 1 first, one PR at a time, and stop for the owner to merge each one. Ask before changing a decision.

**State.** `main` is green. M0 to M4 are merged. The suite runs in CI (34 end-to-end tests, about 2.5 minutes for the job), with per-package coverage floors for Python and thresholds for the web tests. Open issues worth knowing: #19 (deferred tests), #123 (token refresh may keep a forgotten sandbox alive), #139 (a held-back dependency upgrade), #149 (old drone keys can reappear in Redis for about 30 seconds after a restart), #155 (a flaky timing test in the integration job).

**How the work is done here.**
- Trunk-based. One task, one branch, one pull request, conventional commits, squash merge. A person merges every PR. Contracts land first when a task changes messages or the API.
- Design first: a short plan is shown and approved before anything is built.
- Tests: the lowest layer that can prove the behaviour, one behaviour per test, setup and cleanup in fixtures, **never a `try` in a test** (`make test-infra` enforces it). `make check` runs what CI runs, including the type check of `tests/` and `tools/` and the coverage gates: run all of it before pushing.
- Security: never commit secrets; secrets reach code through environment variables with no defaults; never log tokens or full request headers; permission and namespace checks happen on the server; nothing unscrubbed is uploaded from CI.
- The repository is public: no personal data and nothing from any employer.
- Reviews of a pull request are done by a second tool from a prompt that says to use a separate worktree. Findings are checked against the code before anything is fixed.
- The Mac used for local runs can sleep overnight and stall long runs; repeated runs for flakiness are done on CI.

**Where to read more.** `CLAUDE.md`, `docs/adr/` (0019 sandboxes, 0021 the E2E framework), `docs/architecture/`, `docs/security/threat-model.md`, `.claude/skills/`.
