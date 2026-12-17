---
name: choosing-tests
description: How to decide which kind of test to write for a change in Skyhaul (unit, concurrency, contract, integration, API layer, API E2E, UI E2E, component, eval), where it goes, and what each layer may touch. Use when writing the test notes of an issue, planning tests for a change, or reviewing whether a test sits at the right layer.
---

# Choosing the right test

The rule from CLAUDE.md: **prove each behaviour at the lowest layer that can prove it.** Lower layers are faster, steadier and point at the cause. A higher layer is added only for what the lower ones cannot show: that the parts are wired together.

The design and the move plan: `docs/architecture/test-architecture.md`.

## The layers in this project

| Layer | Proves | Lives in | Run with |
|---|---|---|---|
| **Python unit** | one function, class or handler: rules, state machines, the role table, codec | `services/*/tests/unit/`, `contracts/tests/unit/` | `make test` (`pytest -m "not integration"`) |
| **Concurrency** | thread-safety of shared state (jobs board, outbox, shutdown) | `services/drone_sim/tests/concurrency/` | `make test`; run 3 times, not 10 |
| **Contract** | the shape agreed between parts: JSON Schemas and their golden examples, the OpenAPI spec equals the app, generated types and routes, no drift | `contracts/tests/`, `test_openapi_spec.py` | `make contracts-check`, `make openapi-check` |
| **Integration** | **production functions and classes, called directly**, against real Postgres, RabbitMQ or Redis (Testcontainers). Only what a request cannot show | `services/*/tests/integration/`, marker `integration` | `make test-integration` (needs Docker) |
| **API** | **one service's HTTP and Socket.IO interface, through requests only**: every rule of every endpoint | `services/*/tests/api/` (see "Where a test goes today"), marker `integration` | `make test-integration` |
| **API E2E** | a flow across deployed services with no browser, and the edge (nginx, CSP, body limit) | `tests/api/` | `make e2e` |
| **UI E2E** | a critical journey through the real browser and the real stack | `tests/ui/`, Playwright | `make e2e` |
| **Web unit** | a Pinia store, composable or pure function (merge rules, filters, validation) | next to the source, `*.test.ts` (jsdom) | `pnpm test` in `web/` |
| **Web component** | one Vue component in a real browser: what the user sees and does | next to the `.vue`, `Name.test.ts` | `pnpm test:components` |
| **AI eval** | copilot tool choice and arguments, triage accuracy, with a real model | `tests/evals/` | `make copilot-eval` (fake LLM, every PR); real model nightly and on demand |

Smoke after a deploy, stress and real-model evals are CI jobs, not layers.

Roughly the pyramid: many unit and component tests; the API layer as the bulk of the backend tests; a small integration layer; a handful of API E2E flows; 10 to 15 UI E2E journeys.

## Decide in this order

Ask these questions top to bottom and stop at the first yes. Write the test there.

1. **Can I prove it by calling one function or one store action with plain inputs?** Unit test. Most business rules end here: a mission state transition, a status merge order, payload validation, a battery threshold.
2. **Is the risk two threads touching the same state?** Concurrency test, only where there is real shared state.
3. **Is it about what one component shows or does** (text, label, enabled state, keyboard, an emitted event, an error message)? Component test. Fake the API with the fake endpoints, never the real one.
4. **Is it about the shape or version of a message or an endpoint** (a new field, a renamed type, a required property, a route's permission)? Contract test: change the schema or spec, regenerate, and let the drift check fail. Do not re-test the shape in other layers.
5. **Is it about what an endpoint or a socket event answers** (a status code, a body, who may call it, what another tenant sees, a rate limit, an audit entry, which room gets a push, which command is published)? API-layer test, through requests only.
6. **Does it depend on a real database, broker or cache in a way no request can show** (a migration, a constraint, a DB role, an index, a publisher confirm, redelivery, Redis expiry, a race on a lock or a stale object)? Integration test: call the function or class directly. For the ingestor and the simulator, which have no HTTP, their message-in, state-out tests are integration too.
7. **Is it a flow that crosses services** (a command goes through the API and the broker to the drone, the ACK comes back, the ingestor stores it and the sender is told)? API E2E: one happy path plus the failure cases that matter (NACK, timeout, link loss), using fake drones and the simulator's fault injection.
8. **Is it a journey that only exists in the browser on the real stack** (log in, see a drone move, send a command, see ACKED; a fault shows an alert)? UI E2E. Only the critical journeys, and only if no lower layer can show it.

For how to write API-layer tests and layers 7 and 8, follow the `e2e-tests` skill: one client, no endpoints in tests, happy paths and critical flows only at E2E.

If a behaviour seems to need layer 8, first ask whether layers 3, 5 and 7 already prove it: a component test for what the user sees, an API-layer test for what the endpoint answers, and an API E2E for what the system does.

## What each layer may touch

| Layer | May | Must not |
|---|---|---|
| **Unit** | call production code with plain inputs; build what it can instead of mocking | start a container, open a socket, carry the `integration` marker |
| **Integration** | call the production function or class under test; build inputs with production models; assert on rows, keys, queues, confirms, `EXPLAIN` plans | build or serve the Flask app; use the `tests/infra` API client, a test client, a Socket.IO client or any HTTP request |
| **API** | serve the app from `create_app` and `Config`; send requests and listen to events through the `tests/client` client, from the layer's own `skyhaul` fixture; inject a fault through a product seam (a `create_app` argument or a `Config` value); read the published command with the broker listener | import anything else from a service package, or anything from `tests/infra` or `tests/ui`; patch production code (`monkeypatch` of internals); mint a token; take an expected answer from production code; run another Skyhaul service (the ingestor, the simulator); write a path |
| **API E2E / UI E2E** | what the `e2e-tests` skill allows: the deployed stack, fake drones, the simulator's control API, named read-only queries, and the named write methods of the E2E database clients (ADR 0028) | import a service package; check one endpoint's rules (API layer) or a label or control state (component) |

- **Starting a service is not testing it.** `create_app` and `Config` are the only production imports of the API layer.
- **Below E2E, one Skyhaul service per test.** A broker listener or a fake drone stands in for the other side; a second real service makes it E2E.
- **A fault comes from a product seam, never a patch.** If the seam is missing, the same PR adds it to the product (`create_app` argument, `Config` value) with a unit test. A fault that has no reasonable seam (a failing `Session.flush`) is a sign the test belongs lower: test the function in integration or unit.
- **The expected value never comes from the code under test.** Write it in the test, or read it from a contract (the OpenAPI spec's `x-permission` and `x-role-permissions`, the JSON Schemas).
- **Time is a fixture.** Timeouts, sweeps and expiry are proven by moving a clock, absence by a fence. Never `sleep`.

## Where a test goes today

The move is in progress (`docs/architecture/test-architecture.md`, phases 2 to 6). Until a target folder exists, use the interim home. The boundaries above apply now, wherever the file sits.

| Layer | Target | Today, until it exists |
|---|---|---|
| Unit | `services/<svc>/tests/unit/` | `services/{api,copilot,fleet_core}/tests/test_*.py` where `unit/` is missing |
| API | `services/<svc>/tests/api/<domain>/`, served app, `tests/client` client, its own `skyhaul` fixture | a new **HTTP-only** file under `services/api/tests/integration/`, using today's actors and `api_support` client (`dispatcher`, `make_actor(Role.VIEWER)`); `Role` may be imported as data. It adds no patch, no minted token, no service call, and writes to the database only through the existing fixtures (`make_user`) or for data no endpoint can create. Never add a test to a file that also calls service functions, patches or runs the simulator |
| API E2E / UI E2E | `tests/e2e/api/`, `tests/e2e/ui/` | `tests/api/`, `tests/ui/` |
| Clock | an injected `Clock` | a short `Config` timeout plus a fence (phase 3 adds the clock) |

## Worked examples from this project

| Change | Test |
|---|---|
| Battery under 20% shows "LOW" | component (`BatteryBar`) |
| A late ACK beats TIMED_OUT in the command list | web unit (commands store) |
| `drone.state` older than the stored one is dropped | web unit (fleet store) |
| Search box filters rows by name or id | web unit (filter selector) + one component test of the box |
| New optional field on `POST /commands` | contract (schema + OpenAPI), then unit for the handler, then API layer for the stored and published result |
| Every protected route answers 403 `forbidden` to a role without the permission, and audits the denial | API layer (the permission matrix; expected answers from the spec's `x-permission`) |
| A broker that is unreachable turns `POST /commands` into 503 and the command into FAILED | API layer, with a refusing `publisher` passed to `create_app` |
| A late ACK after TIMED_OUT wins once; a later NACK changes nothing | ingestor integration (`store.apply_reply` on real Postgres) |
| Bulk alert removal can use the live-drone index | integration (`EXPLAIN` on real Postgres, calling the query builder) |
| Two API replicas must not double-publish a command | integration (real RabbitMQ) |
| A command to a drone in link loss times out and shows TIMED_OUT | API E2E with `LINK_LOSS` injected; the label itself is a component test |
| Dispatcher logs in, selects a drone, sends ARM, sees SENT then ACKED | UI E2E (one happy path) |
| Jobs board loses a job when two handlers upsert at once | concurrency |
| Migration adds a column | integration (upgrade, downgrade, upgrade again) |
| A viewer cannot send a command | unit for the role table, API layer for the 403 (the permission matrix), one component test that the form is hidden |

## Rules

- **One layer per behaviour.** Do not prove the same rule in unit, API, component and E2E. Higher layers assert the wiring, not the rule.
- **Every acceptance criterion maps to at least one test**, and the issue's test notes name the layer for each.
- **A UI E2E test needs a written reason** it cannot live lower. Keep the suite at 10 to 15 journeys.
- **Mock only the boundary you do not own.** Component tests fake the HTTP API; unit tests fake nothing they can build; integration and API-layer tests do not mock the database, the cache or the broker.
- **Faults come from the simulator** in E2E (`LINK_LOSS`, `NACK_NEXT`, `REPLY_DELAY`, `BATTERY_DRAIN`, `GPS_DRIFT`), and from product seams in the API layer. Never from patched code.
- **No `try`/`except`/`finally` in a test body, at any layer.** Cleanup (a connection, a fault, a thread, a temporary setting, a subprocess) is a fixture with `yield`, which also runs after a failure; an expected error is `pytest.raises` (or `refused(...)` in the API layer and E2E); a thread worker that catches exceptions is a module-level helper, because the check reads nested functions of a test too. Fixtures and helpers may use `try`. `make test-infra` enforces it for every test in the repository (`tests/infra_tests/test_no_try_in_tests.py`).
- **Retries only in E2E**, and recorded as flaky. Below E2E a flaky test is fixed or deleted, never retried.
- **Light mode (see CLAUDE.md):** one test per promised behaviour, one happy path per feature at the E2E layer, extras go to issue #19.
- **If the right layer does not exist yet** (the AI evals start in M5): write the lowest test that can exist now, and add the missing higher-layer test to the "Deferred to #19" list of the PR.

## Smells

- A UI E2E test for something a component test shows (a label, a disabled button).
- A unit test that mocks so much it only tests the mocks.
- An integration test that builds the app or sends a request: it is an API-layer test.
- An integration test that asserts an endpoint's rules instead of infrastructure behaviour.
- An API-layer test that imports a service function, patches production code, mints a token, or asks production code what the answer should be.
- A module below E2E that runs the ingestor or the simulator beside the API: it is E2E in disguise.
- A path such as `"/api/v1/missions"` written in a test.
- A test that passes when the feature is deleted (assertion too weak).
- A sleep instead of a wait on state, a clock or a fence.
- The same case written at three layers.

## Before you write a test

- [ ] I named the behaviour in one sentence.
- [ ] I went down the questions above and picked the first layer that can prove it.
- [ ] No lower layer already proves it.
- [ ] The test touches only what its layer may touch.
- [ ] The test notes in the issue (or PR) say which layer and why.
