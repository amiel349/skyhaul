# Test architecture: target and migration

Status: proposed · 2026-12-17

Evidence: [`docs/reviews/2026-12-test-architecture-review.md`](../reviews/2026-12-test-architecture-review.md), the design review of PR #313, and the Test Auditor's review of this design. This replaces the plan in PR #313 (`test-layers-refactor.md`). That PR set the boundary rule; this document keeps the rule and changes how it is built.

## Why

- **Two layers share one folder.** `services/api/tests/integration/` holds tests that call production functions on real infrastructure and tests that send HTTP requests. Many files do both.
- **Two modules run other services.** `test_missions.py` and `test_commands.py` run the simulator (a subprocess) and the ingestor (a thread) beside the API. They share that live system across tests. CI shows the result: #305/#306 and #311. Those were 2 of the last 3 failed CI runs.
- **The API tests reach into production code.** They patch internals (14 `monkeypatch` uses), mint tokens with `issue_for`, and take expected answers from `has_permission`.
- **Two client sets.** `services/api/tests/api_support` (Flask test client, raw responses) and `tests/client` (httpx, typed) describe the same API twice.

## Principles

1. **A layer is defined by what the test drives.** Integration calls functions. The API layer sends requests. E2E drives a deployed stack.
2. **Below E2E, a test runs one Skyhaul service.** A stand-in at the broker is fine. A second real service is E2E.
3. **Seams live in the product.** A fault is a `create_app` argument or a `Config` value, never a patch of internals.
4. **Time is injected.** Code that waits or expires reads a `Clock`. Tests move the clock and prove absence with a fence. Nothing sleeps.
5. **No endpoint is written in a test.** Tests call one client, whose routes come from the OpenAPI spec.
6. **Retries only in E2E, and always recorded.** Below E2E, a flaky test is a bug.

## The layers

| Layer | Where | Drives | Real dependencies | Proves |
|---|---|---|---|---|
| **Unit** | `services/<svc>/tests/unit/`, `contracts/tests/unit/` | a function, class or handler | none | rules: state machines, the role table, codec, handlers, physics, batching, copilot tool choice with the fake LLM |
| **Concurrency** | `services/drone_sim/tests/concurrency/` | threads on shared state | none | the jobs board, publisher-only-sends, shutdown |
| **Contract** | `contracts/tests/` | schemas, specs, generated code | none | the JSON Schemas and golden examples (`contracts/examples/`), the OpenAPI spec equals the app, generated types and routes up to date |
| **Integration** | `services/<svc>/tests/integration/` | **production functions and classes, directly** | Postgres, Redis or RabbitMQ (Testcontainers) | only what a request cannot show: migrations, constraints, DB roles, `EXPLAIN`, publisher confirms, acks, redelivery, dead-letter, Redis expiry and ACLs, races on locks and stale objects. For the ingestor and the simulator, which have no HTTP: messages in, rows, keys and messages out |
| **API** | `services/<svc>/tests/api/` for the services with HTTP: `api`, `copilot`, `drone_sim` (control API) | **HTTP and Socket.IO only**, through the `tests/client` client, against the app served on `127.0.0.1:0` | Postgres, Redis, RabbitMQ | every rule of every endpoint: status, body, validation, permissions per role, tenant and visitor isolation, idempotency, rate limits, audit, push rooms; the command the API publishes |
| **E2E API** | `tests/api/` (target `tests/e2e/api/`) | the deployed stack over HTTP and Socket.IO | the compose stack, fake drones, the simulator | flows that cross services (command ACK, NACK, timeout, link loss; mission lifecycle; isolation smoke) and the edge (nginx, CSP, body limit, proxy) |
| **E2E UI** | `tests/ui/` (target `tests/e2e/ui/`) | a browser on the deployed stack | the stack plus the web app behind nginx | 10 to 15 critical journeys |
| **Web unit** | next to the source, `*.test.ts` (jsdom) | a store, composable or function | none | merge rules, filters, formatting |
| **Web component** | next to the `.vue`, `Name.test.ts` (browser) | one component | MSW fake endpoints | what the user sees and does; pushes arrive through `fakeSocket.push` |

Smoke (after a deploy), stress (200 drones) and real-model evals are CI jobs, not layers.

The **command loop** is split across three layers:

- **API:** `POST /commands` publishes the right message. A small broker listener in the API layer's own support code reads it; there is no drone and no ingestor.
- **Ingestor integration:** a reply becomes the right row, key and push. A late ACK wins once; a NACK never moves a command back; the sweep times out on the clock.
- **E2E API:** the round trip, one test per outcome.

## The shared test code: `tests/client`, and `tests/infra` for E2E

[ADR 0028](../adr/0028-shared-test-client.md). The one client is its own package, `tests/client`. It imports nothing from `tests/infra`, `tests/ui`, Playwright or a service package, so the API layer can use it without reaching the E2E framework. `tests/infra` stays the E2E framework core (stack, fake drones, simulator, waits, artifacts) and builds on `tests/client`; the browser layer stays in `tests/ui/infra`. `services/api/tests/api_support` was deleted when the last domain moved. `test_layers.py` checks the directions: `tests/client` imports no other test package, and `services/*/tests/api/` imports nothing from `tests/infra` or `tests/ui`.

**The API layer has its own `skyhaul` fixture**, from `services/<svc>/tests/api/conftest.py`: actors and `api` built from `tests/client`, the app served from `create_app` on `127.0.0.1:0`, its own database access and the broker listener. It has no drones, simulator or browser. The E2E and UI `skyhaul` fixtures stay where they are. A test reads the same in every layer; the folder and the annotation say which.

- **One client** (`tests/client`), on httpx, with typed models, the correlation id and the redacted log. The API layer and E2E use it the same way. Only `base_url` differs: the served app or the stack.
- **Routes are generated** from the OpenAPI spec into `tests/client/routes.py`, keyed by `operationId` (46 today, across both contracts). **Event names** are generated from the spec's `x-socketio` section. `make contracts` does both, and `make contracts-check` fails on drift.
- **One domain method per route.** Domain methods use only the generated route constants. A self-test fails when a domain call passes the wrong parameters or verb for its route or spells a path. A method is added when a case needs it.
- **Success returns a model.** A method whose caller needs a response header returns a small typed result that carries it.
- **Refusals raise `ApiError`**, with status, code, detail, request id and headers. Tests use `with refused(403, "forbidden"):`, built on `pytest.raises`. An invalid body for a validation test goes through `body=`. Headers are named parameters (`idempotency_key=`).
- **Probes that need a path no route has** (an unknown route, a trailing slash, an oversized body) are methods of `tests/client/edge.py`. That file is the only place outside `routes.py` that holds a path literal.
- **Auth goes through the API**: `/auth/login` for staff, `/auth/visitor` for a visitor. No test mints a token.
- **Isolation in the API layer** follows ADR 0004: a namespace and unique users per test, containers once per session, safe under xdist.
- **E2E database writes** (ADR 0028). `tests/infra/db` already has the real Postgres and Redis clients with named read queries; there is no separate mocker. When a test needs state no endpoint or fake drone can create, or that costs real minutes to reach, the PR adds a named write method there, on its own write-capable connection (settings only `tools/e2e_stack.py` sets, loopback hosts only). A test never writes SQL or a raw Redis command, each method states why it exists, and a Redis method touches only a key no running service writes for that test (the ingestor writes `drone:<id>` for any drone of the namespace, issue #149).

## Seams in the product

| Seam | Exists | Use |
|---|---|---|
| `create_app(config, publisher, sandbox_control)` | yes | a refusing or failing publisher, a fake simulator control |
| `Config` | yes | timeouts, limits, sandbox heartbeat (`sandbox_heartbeat_timeout_s`) |
| `Clock`, passed to `create_app` and the ingestor's `run` | **no** (the simulator has `clock.py`) | sweeps, heartbeats, expiry, rate-limit windows. Sized as product work in phase 3 |

Three of today's patches have no cheap product seam. They become tests of the function itself:

| Patch today | Becomes |
|---|---|
| `Session.flush` fails (the drone registry's insert, in the deleted `test_auth_and_registry.py`) | integration: the repository function on a failing session |
| `verify_password` and `verify_dummy` (`:84`, `:98`) | unit: the timing-safe login path |
| a restart in the middle of a socket connect (the old `test_realtime.py`, since moved to the API layer) | integration: `SessionRegistry` directly |

## The permission matrix

The expected answers come from the checked-in OpenAPI spec, not from production code. Each operation's `x-permission` and the spec's `x-role-permissions` are the contract. `make openapi-check` keeps the app equal to the spec, and a change to either shows as a spec diff in review.

The matrix test walks every route in `routes.py`, calls it as every role through one generic `actor.call(operation_id, params)`, and expects 403 exactly where the spec says. A new route without `x-permission` fails the contract test.

## CI

| Stage | Trigger | Runs | Services |
|---|---|---|---|
| Fast | every PR | lint, types, unit, concurrency, contract, web unit and component, `tests/infra_tests` | none (Chromium) |
| Per service | PR, path-filtered, in parallel | that service's `integration/` and `api/` | only what it uses: api PG + Redis + RMQ; ingestor PG + Redis + RMQ; drone_sim RMQ; copilot Redis + fake LLM; fleet_core PG |
| E2E | PR that touches the stack, every push to main | E2E API and UI, 4 workers, up to 3 attempts recorded as flaky, a 5xx fails without a retry | compose stack from this run's images |
| Nightly | schedule | full E2E, the flaky lane, stress, real-model evals | stack plus a real LLM |
| Deploy | after a deploy | smoke | production |

**Coverage.** The per-package floors stay on unit tests (`make test`). A second report, unit plus integration plus API, is published per package, with no gate at first.

## Migration

Every phase is a few small PRs that keep `make check`, `make test-integration` and `make e2e` green. Nothing is deleted before its replacement runs.

### Phase 0 · Reliability (S each)

1. `SimProcess.logs()` skips an unterminated last line; stderr gets its own file (run 49759849862).
2. `VisitorAccess.bearer()` and `.user` wait for the token instead of raising.
3. File the `POST /api/v1/sandbox` 500 hidden by a rerun (run 49495716496). A 5xx during an E2E test fails without a retry.
4. Close #310 as a duplicate of #155. Judge the heartbeat cadence from the envelope `ts`.

### Phase 1 · Stop the shared simulator (S to M)

1. Split `services/api/tests/integration/test_missions.py`. Tests that do not fly get their drones as rows only. The 8 to 10 flying tests move to their own module for now, with a filter by drone on pushes. #311's test (`:701`) does not use `sim` at all, but caught a push from it.
2. Delete the late-reply case in `test_commands.py:313-337`. `services/ingestor/tests/integration/test_commands.py:82` proves the same rule at the right layer, and the E2E command outcomes prove the round trip.
3. Replace the `sleep(1.0)` at `test_missions.py:496` with a fence.

### Phase 2 · One client (M)

1. **Done:** the client moved out of `tests/infra`. `tests/infra/api`, with `artifacts/redaction.py` (`Secret`, `Redactor`), `artifacts/framework_log.py` (`FrameworkLog`) and `actor.py` (`Actor`), became `tests/client`; 93 import lines in 52 files were updated, and `test_layers.py` enforces the directions (see "The shared test code"). A pure move.
2. **Done:** `make contracts` generates `tests/client/routes.py` (one `Route` per operation of both OpenAPI contracts, plus the Socket.IO event names); `contracts-check` fails when it is stale. Domain methods and the UI path constants use the constants. Self-tests (`tests/infra_tests/test_routes.py`): the table equals the spec, each domain call passes exactly its route's path parameters and verb, and no test or framework file spells an `/api/v1` path (`edge.py` keeps the one deliberately wrong path). "Every route has a method" is not enforced: a method is added when a case needs it.
3. **Done:** `ApiError` carries the detail and the response headers (no credential header); `tests.client.refusal.refused(status, code)` asserts a refusal and never accepts a 5xx. `body=` and the other domain methods come with the phase 4 domain that needs each one (nothing is built before a case needs it).
4. **Done** (the broker listener, `BrokerListener` in that conftest, came with the commands domain): the API layer's own fixture, `services/api/tests/api/conftest.py`: the served app (`create_app` on `127.0.0.1:0`), `skyhaul.actor(role)` (a staff user in the database, signed in through `/auth/login` with the shared client), `skyhaul.database()` (a session as the owner), Redis flushed per test. The real stack (`Stack`) moved to `services/api/tests/stack_support.py`, shared with the integration tests. The repository root was already on the import path. The dependency group `client` (httpx) is included by `dev` and `e2e`, so the integration job installs the client without Playwright. Visitors need the sandbox feature and come with the sandbox domain.

ADR 0028 is written with this plan.

### Phase 3 · Product seams (M)

1. **Done:** add `Clock` to `create_app` and the ingestor's `run`; move sweeps, heartbeats, expiry and rate-limit windows to it.
2. **Done:** replace the patches that have a seam (`publisher`, `Config`). Move the three without one to integration and unit (table above): the login decision is `auth.login.refusal` (unit, `test_login_units.py`), the drone insert is `drones.store.insert` (integration, `test_drone_store.py`), and the connect re-check is `realtime.socket.recheck_namespace` (integration, `test_socket_recheck.py`). `switch_on_sandboxes` still swaps the shared app's config; it goes with phase 4's sandboxes domain.

### Phase 4 · The API layer, one domain per PR (M to L)

Create `services/api/tests/api/<domain>/`. For each domain, move the HTTP tests onto the shared client and the served app, and delete their `api_support` versions in the same PR. Auth goes through the API, and expected answers come from the test or the spec. The permission matrix moves first.

Order: permissions and auth, fleet, commands, missions, alerts, realtime, sandboxes, logbook, feedback, health and edge. The function-level tests that remain in `integration/` are checked against the list in "The layers". **Done:** every domain moved, and `api_support` is deleted. **Done:** the flying tests from phase 1 are deleted; the coverage map below shows where each part is proven now.

Coverage map of the flying tests (`integration/test_mission_flights.py`, deleted):

| What it flew | Where it is proven now |
|---|---|
| Launch of a landed drone: ARM, START_MISSION, one correlation id, the events | API layer `missions/test_missions.py` (broker listener), `missions/test_conditional_launch.py` |
| START_MISSION ACK makes it ACTIVE; a NACK makes it FAILED with the reason and a MISSION_FAILED alert | ingestor integration `test_commands.py` |
| MISSION_STATUS moves it to COMPLETED or ABORTED; the telemetry is stored | ingestor integration `test_missions_alerts.py`, `test_ingestor.py` |
| A NACKed ARM leaves the drone LANDED, so TAKEOFF, GOTO and START_MISSION are INVALID_STATE | simulator unit `test_handler_*.py` |
| Abort sends LAND, RETURN_HOME or a GOTO marked to end the mission; GOTO needs a target | API layer `missions/test_missions.py` |
| Fly-to sends ARM, TAKEOFF and GOTO under one request; a drone off the ground is 409 | API layer `commands/test_commands.py` |
| A mission stays ACTIVE through a link loss | ingestor integration `test_missions_alerts.py` |
| The whole flight, abort and fly-to with the simulator | E2E UI `tests/ui/test_missions.py`, `tests/ui/test_commands.py` |

Then the same for `copilot` and the simulator's control API.

### Phase 5 · E2E (M)

1. Move server proofs from Playwright to E2E API: mission abort to home, visitor-to-visitor 404, refused refresh after sign-out.
2. Cut the UI suite toward 10 to 15 journeys. Drop the component-level checks the review names.
3. Make the "newest first" Logs tests independent of the API's own order.

### Phase 6 · Layout, CI and web (S to M)

1. Move the loose unit tests into `unit/` in `api`, `copilot` and `fleet_core`.
2. Split the CI integration job per service. Publish the merged coverage report.
3. Rename `tests/api` and `tests/ui` to `tests/e2e/api` and `tests/e2e/ui`, in its own PR. The cost: the Makefile, CI, quarantine ids (the bot's history restarts), the skills, the plans check and the README counts.
4. **Done.** Web: a `fakeSocket.push(event, data)` helper (`web/tests/fake-socket.ts`; `renderComponent(..., { realtime: true })` opens the socket for a component that is not a view); the store `apply*` calls in the 19 component test files that used them are replaced (#340, and the second PR). Left: the DronesView, FleetView and MissionsView tests call the socket handlers directly, and no web test compares the event names with the spec's `x-socketio` section.

## Done when

- `services/*/tests/integration/` sends no request, and `services/*/tests/api/` imports nothing from a service but `create_app` and `Config`.
- No test outside E2E runs two Skyhaul services together.
- No test or domain method writes a path; every route has one domain method.
- No test patches production code or sleeps.
- `api_support` is gone, and `services/*/tests/api/` imports nothing from `tests/infra`.
- The integration job time and the E2E rerun rate are not higher than before phase 1 (baseline: 5 min; 4 of the last 29 E2E runs had a rerun).
