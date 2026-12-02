# M5 · SkyhaulAI chat

Status on 2026-12-02: **not started**. M0 to M4 are done. This note holds the milestone's tasks, the decisions already taken, what exists to build on, and what a planner should settle first. It is written so that someone new (or an agent) can plan the work without the earlier conversations.

## Goal and done when

A visitor of the public demo types a plain sentence such as "Send drone 1 to Azrieli Towers", sees the command the chat proposes, confirms it, and the drone flies there. The chat is covered by E2E tests (with a fake model) and by evals.

The chat is a way to give orders in words. The model only turns a sentence into a small JSON structure; **the server validates it and calls the fleet API with the visitor's own permissions.** The model never holds a token and never invents coordinates.

## Tasks (from the roadmap)

| Task | What | Size |
|---|---|---|
| Chat panel | An "Ask SkyhaulAI" drawer in the visitor console: plain-text messages, suggestion chips, confirm cards for commands that move a drone, live ACK and NACK status | M |
| Intent parsing | The model turns a sentence into JSON actions (send a command, plan a mission, answer a question about the fleet). The server validates against a schema and calls the API as the visitor. At most 3 actions per message | M |
| Named places | A list of Tel Aviv landmarks with coordinates, resolved by our own lookup. A place outside the demo area gets a polite refusal. No RAG: the context is small enough for the prompt | S |
| Model providers | One small interface with three providers: a free-tier model for the public demo, Claude for development and evals, a scripted fake for CI. A rule-based parser is the fallback when the free tier is rate limited | M |
| Fake LLM server | Scripted responses keyed per test, for deterministic E2E | M |
| Copilot evals | Golden prompts with expected actions. A scored report on every PR against the fake model, and nightly against the real one | M |
| Safety cases | Prompt injection through drone names and alert text, permission and namespace bypass attempts, per-visitor and global request budgets | S |

## Decisions already taken

- **No RAG.** The fleet snapshot, the command schema and the place list fit in one prompt.
- **The server decides, not the model.** The model's output is data: validated against a schema, at most 3 actions, executed through the existing API with the caller's own token. A viewer cannot fly drones through the chat; a visitor can only touch their own sandbox.
- **Commands that move a drone need a confirmation click** (a confirm card), then show live ACK and NACK.
- **Alert text, NACK detail and drone names are data, never instructions** (see `docs/architecture/m1-design.md`, a golden example already carries an injection-style alert text).
- **Model output is rendered through DOMPurify**, never with `v-html` on raw text (see the frontend agent notes and the threat model).
- **Cost stays capped.** PR CI uses the fake LLM and needs no key. The demo gets its own key or free tier with a spend limit, a per-visitor and a global request budget, and a scripted fallback. Target ceiling for the whole demo: about 15 USD a month (see M7).
- **Providers** (to confirm when planning): a free-tier model for the public demo, Claude for development and evals (`ANTHROPIC_API_KEY`, empty in `.env.example`, a dedicated key with a spend limit), a scripted fake for CI.
- **No login for visitors.** A visitor session with a namespace claim is what the chat acts as.

## What exists to build on

- **Visitor sandboxes** (ADR 0019): a visitor gets a short-lived session and a namespace of their own with a small simulated fleet. `GET/POST/DELETE /sandbox` and `POST /sandbox/faults` exist. Permissions: a visitor holds the dispatcher permissions plus `sandbox:use` (`services/api/src/skyhaul_api/auth/permissions.py`).
- **The fleet API** (`contracts/openapi/fleet-api.v1.json`): drones, commands (with ACK, NACK, timeout), missions (create, start, abort, cancel), alerts. Every query is scoped by namespace; a resource of another namespace is 404.
- **Realtime**: Socket.IO rooms per namespace, so the chat's results (command updates) arrive like any other event.
- **The MCP server** (`services/mcp_sim`): a worked example of exposing operations as typed tools with strict argument schemas.
- **The web console**: Vue 3 + TypeScript, Pinia stores, a shared button and dropdown, a confirm dialog widget, and a component-test convention (one browser test per component).
- **Test infrastructure** (the part to reuse): the E2E stack with the real simulator, a fake drone, the visitor actor (`skyhaul.new_visitor()`), page objects, the upload gate for CI artifacts, quarantine rules. Layer rules: `.claude/skills/choosing-tests/` and `.claude/skills/e2e-tests/`.
- **The threat model** already lists the chat rows (prompt injection, XSS from model output, key cost abuse, fake LLM only in the test profile): `docs/security/threat-model.md`, status "planned". Update it in the same PRs that add the surface.

## To settle first (the planner's list)

1. **Where it lives.** A new `services/copilot` service, or a module of the API? What is the call path from the browser (a REST endpoint per message, streaming or not) and how is the visitor's token passed on to the fleet API?
2. **The action contract.** The JSON schema of an action (type, drone, target, place), its versioning (contracts come first, `docs/adr/0005-contract-versioning.md`), and the exact validation and error messages the chat shows.
3. **Providers.** Real limits and terms of the free tier, the interface, the rule-based fallback, how a provider failure is shown, how keys reach the service (environment only, never logged).
4. **Budgets and abuse.** Numbers for the per-visitor and global request budgets, where the counters live (Redis, like the existing rate limits), what the visitor sees when a budget is spent.
5. **Confirmation.** How a proposed action is held until the click, how long it stays valid, what happens if the drone's state changed meanwhile.
6. **Evals and tests.** The golden prompt set and its scoring, which layer proves what (unit for parsing and validation, integration for the API calls, component for the panel, a small E2E set with the fake LLM server). Apply the lowest-layer rule: check the lower layers before proposing an E2E test.
7. **Split into pull requests.** One task, one branch, one PR; contracts and the design note first. A suggested start, to be changed by the planner: ADR and contracts, then providers and the fake LLM, then intent parsing and places, then the API endpoint, then the panel, then evals and safety cases, then the E2E set.

## Handoff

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
