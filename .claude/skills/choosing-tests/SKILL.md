---
name: choosing-tests
description: How to decide which kind of test to write for a change in Skyhaul (unit, concurrency, contract, integration, component, API E2E, UI E2E, eval) and where it goes. Use when writing the test notes of an issue, planning tests for a change, or reviewing whether a test sits at the right layer.
---

# Choosing the right test

The rule from CLAUDE.md: **prove each behaviour at the lowest layer that can prove it.** Lower layers are faster, steadier and point at the cause. A higher layer is added only for what the lower ones cannot show: that the parts are wired together.

## The layers in this project

| Layer | Proves | Lives in | Run with |
|---|---|---|---|
| **Python unit** | one function, class or handler: rules, state machines, permissions, codec | `services/*/tests/` (`unit/`, `test_*.py`), `contracts/tests/` | `make test` (`pytest -m "not integration"`) |
| **Concurrency** | thread-safety of shared state (jobs board, outbox, shutdown) | `services/drone_sim/tests/concurrency/` | `make test`; run 3 times, not 10 |
| **Web unit** | a Pinia store, composable or pure function (merge rules, filters, validation) | next to the source, `*.test.ts` (jsdom) | `pnpm test` in `web/` |
| **Web component** | one Vue component in a real browser: what the user sees and does | next to the `.vue`, `Name.test.ts` | `pnpm test:components` |
| **Contract** | the shape agreed between parts: JSON Schemas, the OpenAPI spec, generated types, no drift | `contracts/`, `test_openapi_spec.py` | `make contracts-check`, `make openapi-check` |
| **Integration** | our code's own functions and classes, **called directly**, against real Postgres, RabbitMQ or Redis (Testcontainers): migrations, queries, indexes, publisher confirms, consumer acks, ingestor writes, the reaper. Never over HTTP | `services/*/tests/integration/<domain>/`, marker `integration` | `make test-integration` (needs Docker) |
| **API** | one service's HTTP and Socket.IO interface, **and nothing else of it**: every endpoint's status codes, bodies, permissions per role, validation, tenant and visitor isolation, idempotency, rate limits, audit, pushes. The app is built in process from `create_app` with real Postgres, Redis and RabbitMQ, and driven through `api_support` | `services/api/tests/api/<domain>/`, marker `integration` | `make test-integration` (needs Docker) |
| **API E2E** (system) | a flow across deployed services with no browser: REST call, broker, drone, ingestor, stores, push | `tests/api/` | `make e2e` |
| **UI E2E** | a critical journey through the real browser and the real stack | `tests/ui/`, Playwright | `make e2e` |
| **AI eval** | copilot tool choice and arguments, triage accuracy | repo-root `tests/` (M5/M6) | eval harness |

Roughly the pyramid: many unit and component tests, fewer integration, API-layer and contract tests, a handful of API E2E flows, about 15 UI E2E journeys at most.

> **Transition (`docs/architecture/test-layers-refactor.md`).** The folders `services/*/tests/unit/` (for `api`, `copilot`, `fleet_core`) and `services/api/tests/api/`, and the `api_support` modules `faults`, `seed`, `expected` and `stored`, are **targets: they do not exist yet**. Phase 2 of the plan creates the folders, phase 3 the modules. Until then:
> - a new unit test of those three services goes beside the existing loose ones;
> - a new endpoint test goes in a **new HTTP-only file** under `services/api/tests/integration/`. It may use `db_session` and the existing fixtures for setup, but it does not call service code as the thing under test and does not take its expected values from production code;
> - a new integration test calls production functions and sends no request;
> - no test is added to a mixed file (one that both sends requests and calls service code).

## Decide in this order

Ask these questions top to bottom and stop at the first yes. Write the test there.

1. **Can I prove it by calling one function or one store action with plain inputs?** Unit test. Most business rules end here: a mission state transition, a status merge order, payload validation, a battery threshold.
2. **Is the risk two threads touching the same state?** Concurrency test, only where there is real shared state.
3. **Is it about what one component shows or does** (text, label, enabled state, keyboard, an emitted event, an error message)? Component test. Fake the API with the fake endpoints, never the real one.
4. **Is it about the shape or version of a message or an endpoint** (a new field, a renamed type, a required property)? Contract test: change the schema or spec, regenerate, and let the drift check fail. Do not re-test the shape in other layers.
5. **Does it depend on a real database, broker or cache behaving as it does** (a SQL constraint, a migration, an index, a publisher confirm, a routing key, Redis expiry)? Integration test: call the function or class directly. A mock cannot prove it.
6. **Is it about what an endpoint or a socket event answers** (a status code, a body, who may call it, what another tenant sees, a rate limit, an audit entry, which room gets a push)? API-layer test, through `api_support`.
7. **Is it a flow that crosses services** (a command goes through the API and the broker to the drone, the ACK comes back, the ingestor stores it and the sender is told)? API E2E, one happy path plus the failure cases that matter (NACK, timeout, link loss), using fake drones and the simulator's fault injection.
8. **Is it a journey that only exists in the browser on the real stack** (log in, see a drone move, send a command, see ACKED; a fault shows an alert)? UI E2E. Only the critical journeys, and only if no lower layer can show it.

For how to write layers 7 and 8, follow the `e2e-tests` skill: happy paths and critical flows only, never component-level checks.

If a behaviour seems to need layer 8, first ask whether layers 3, 6 and 7 already prove it: a component test for what the user sees, an API-layer test for what the endpoint answers, and an API E2E for what the system does.

## Layer boundaries

Each layer touches only what it needs. Phase 1 of the refactor plan adds a check to `make test-infra` (`tests/infra_tests/test_layer_boundaries.py`) that enforces these, with today's violations on an allowlist that may only shrink. Until it lands, the reviewer enforces them.

| Layer | May | Must not |
|---|---|---|
| **Unit** | call production code with plain inputs; build what it can instead of mocking | start a container, open a socket, carry the `integration` marker |
| **Integration** | call the production function or class under test directly, with real Postgres, Redis or RabbitMQ; build inputs with production models and builders; assert on rows, keys, queues, confirms, `EXPLAIN` plans | build the Flask app; import `api_support`, `create_app`, `flask.testing`, a Socket.IO client, `httpx` or `requests`; send any request |
| **API** | build the app with `create_app` and `Config`; send HTTP requests and Socket.IO events through `api_support`; set up through the API or a named `api_support.seed` helper; inject a fault only through a named `api_support.faults` fixture; read what was stored through named `api_support.stored` queries | import any other production code (`skyhaul_api`, `skyhaul_fleet_core`, `skyhaul_ingestor`) or `sqlalchemy`, `redis`, `pika`; use `monkeypatch` or `db_session`; take the expected answer from production code (for example `has_permission`: use the `api_support.expected` table); run the ingestor or the simulator |
| **API E2E / UI E2E** | what the `e2e-tests` skill allows: the deployed stack, fake drones, the simulator's control API, named read-only queries; `skyhaul_contracts`, and from `skyhaul_fleet_core` only its `keys`, `namespaces` and `live_state` read helpers | import a service package (`skyhaul_api`, `skyhaul_ingestor`, `skyhaul_drone_sim`); check one endpoint's rules (API layer) or a label or control state (component) |

- **Starting a service is not testing it.** The app factory and config types are the only production imports of the API layer.
- **A seam is not a patch.** A fault seam lives in `api_support/faults.py`, names the production hook it uses in its docstring, and is a `yield` fixture that undoes itself. A test that needs a new fault adds a seam; it does not patch code inline.
- **The expected value never comes from the code under test.** Write it in the test, or take it from a fixed table that a unit test pins.
- **A test that needs two services running together is system E2E**, or belongs to the integration tests of the service that consumes the messages.

## Worked examples from this project

| Change | Test |
|---|---|
| Battery under 20% shows "LOW" | component (`BatteryBar`) |
| A late ACK beats TIMED_OUT in the command list | web unit (commands store) |
| `drone.state` older than the stored one is dropped | web unit (fleet store) |
| Search box filters rows by name or id | web unit (filter selector) + one component test of the box |
| New optional field on `POST /commands` | contract (schema + OpenAPI), then unit for the handler |
| Two API replicas must not double-publish a command | integration (real RabbitMQ) |
| Bulk alert removal can use the live-drone index | integration (`EXPLAIN` on real Postgres, calling the query builder) |
| Every protected route answers 403 `forbidden` to a role without the permission, and audits the denial | API layer (the permission matrix, expected answers from the `api_support.expected` table) |
| A broker that is unreachable turns `POST /commands` into 503 and the command into FAILED | API layer, with the `faults` seam for the broker |
| A command to a drone in link loss times out and shows TIMED_OUT | API E2E with `LINK_LOSS` injected; the label itself is a component test |
| Dispatcher logs in, selects a drone, sends ARM, sees SENT then ACKED | UI E2E (one happy path) |
| Jobs board loses a job when two handlers upsert at once | concurrency |
| Migration adds a column | integration (upgrade, downgrade, upgrade again) |
| A viewer cannot send a command | unit for the role table, API layer for the 403 (the permission matrix), one component test that the form is hidden |

## Rules

- **One layer per behaviour.** Do not prove the same rule in unit, component and E2E. Higher layers assert the wiring, not the rule.
- **Every acceptance criterion maps to at least one test**, and the issue's test notes name the layer for each.
- **A UI E2E test needs a written reason** it cannot live lower. Keep the suite near 15 journeys.
- **Mock only the boundary you do not own.** Component tests fake the HTTP API; unit tests fake nothing they can build; integration and API-layer tests do not mock the database, the cache or the broker. An API-layer fault comes from a named seam, never from a patch in the test.
- **Faults come from the simulator**, not from patched code, in E2E: `LINK_LOSS`, `NACK_NEXT`, `REPLY_DELAY`, `BATTERY_DRAIN`, `GPS_DRIFT`.
- **No `try`/`except`/`finally` in a test body, at any layer.** Cleanup (a connection, a fault, a thread, a temporary setting, a subprocess) is a fixture with `yield`, which also runs after a failure; an expected error is `pytest.raises`; a thread worker that catches exceptions is a module-level helper, because the check reads nested functions of a test too. Fixtures and helpers may use `try`. `make test-infra` enforces it for every test in the repository (`tests/infra_tests/test_no_try_in_tests.py`).
- **Light mode (see CLAUDE.md):** one test per promised behaviour, one happy path per feature at the E2E layer, extras go to issue #19.
- **If the right layer does not exist yet** (the AI evals start in M5): write the lowest test that can exist now, and add the missing higher-layer test to the "Deferred to #19" list of the PR.

## Smells

- A UI E2E test for something a component test shows (a label, a disabled button).
- A unit test that mocks so much it only tests the mocks.
- An integration test that asserts business rules instead of real infrastructure behaviour.
- An integration test that builds the app or sends a request: it is an API-layer test.
- An API-layer test that imports a service function, patches production code, writes to the database itself, or asks production code what the answer should be.
- An API-layer or integration module that runs another service (the ingestor, the simulator) beside the code under test, with state shared across tests: it is system E2E in disguise. A service's own integration tests may run that service.
- A test that passes when the feature is deleted (assertion too weak).
- A sleep instead of a wait on state.
- The same case written at three layers.

## Before you write a test

- [ ] I named the behaviour in one sentence.
- [ ] I went down the questions above and picked the first layer that can prove it.
- [ ] No lower layer already proves it.
- [ ] The test notes in the issue (or PR) say which layer and why.
