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
| **Contract** | `contracts/tests/contract/`, `services/api/tests/contract/` | schemas, specs, generated code | none | the JSON Schemas and golden examples (`contracts/examples/`), the OpenAPI spec equals the app, generated types and routes up to date |
| **Integration** | `services/<svc>/tests/integration/` | **production functions and classes, directly** | Postgres, Redis or RabbitMQ (Testcontainers) | only what a request cannot show: migrations, constraints, DB roles, `EXPLAIN`, publisher confirms, acks, redelivery, dead-letter, Redis expiry and ACLs, races on locks and stale objects. For the ingestor and the simulator, which have no HTTP: messages in, rows, keys and messages out |
| **API** | `services/<svc>/tests/api/` for the services with HTTP: `api`, `copilot`, `drone_sim` (control API) | **HTTP and Socket.IO only**, through the `tests/client` client, against the app served on `127.0.0.1:0` | Postgres, Redis, RabbitMQ | every rule of every endpoint: status, body, validation, permissions per role, tenant and visitor isolation, idempotency, rate limits, audit, push rooms; the command the API publishes |
| **E2E API** | `tests/e2e/api/` | the deployed stack over HTTP and Socket.IO | the compose stack, fake drones, the simulator | flows that cross services (command ACK, NACK, timeout, link loss; mission lifecycle; isolation smoke) and the edge (nginx, CSP, body limit, proxy) |
| **E2E UI** | `tests/e2e/ui/` | a browser on the deployed stack | the stack plus the web app behind nginx | 10 to 15 critical journeys |
| **Web unit** | next to the source, `*.test.ts` (jsdom) | a store, composable or function | none | merge rules, filters, formatting |
| **Web component** | next to the `.vue`, `Name.test.ts` (browser) | one component | MSW fake endpoints | what the user sees and does; pushes arrive through `fakeSocket.push` |

Smoke (after a deploy), stress (200 drones) and real-model evals are CI jobs, not layers.

The **command loop** is split across three layers:

- **API:** `POST /commands` publishes the right message. A small broker listener in the API layer's own support code reads it; there is no drone and no ingestor.
- **Ingestor integration:** a reply becomes the right row, key and push. A late ACK wins once; a NACK never moves a command back; the sweep times out on the clock.
- **E2E API:** the round trip, one test per outcome.

## The shared test code: `tests/client`, and `tests/infra` for E2E

[ADR 0028](../adr/0028-shared-test-client.md). The one client is its own package, `tests/client`. It imports nothing from `tests/infra`, `tests/e2e/ui`, Playwright or a service package, so the API layer can use it without reaching the E2E framework. `tests/infra` stays the E2E framework core (stack, fake drones, simulator, waits, artifacts) and builds on `tests/client`; the browser layer stays in `tests/e2e/ui/infra`. `services/api/tests/api_support` was deleted when the last domain moved. `test_layers.py` checks the directions: `tests/client` imports no other test package, and `services/*/tests/api/` imports nothing from `tests/infra` or `tests/e2e/ui`.

**The API layer has its own `skyhaul` fixture**, built from the parts in `services/api/tests/api_environment`: people from `tests/client`, the app served from `create_app` on `127.0.0.1:0`, test data, database access and events. How to use it: the `api-tests` skill. It has no drones, simulator or browser. The E2E and UI `skyhaul` fixtures stay where they are. A test reads the same in every layer; the folder and the annotation say which.

- **One client** (`tests/client`), on httpx, with typed models, the correlation id and the redacted log. The API layer and E2E use it the same way. Only `base_url` differs: the served app or the stack.
- **Routes are generated** from the OpenAPI spec into `tests/client/routes.py`, keyed by `operationId` (46 today, across both contracts). **Event names** are generated from the spec's `x-socketio` section. `make contracts` does both, and `make contracts-check` fails on drift.
- **One domain method per route.** Domain methods use only the generated route constants. A self-test fails when a domain call passes the wrong parameters or verb for its route or spells a path. A method is added when a case needs it.
- **Every call returns an `ApiResponse`** (`tests/client/response.py`): `status_code`, `headers`, `error`, `detail`, `fields`, and `data`, the validated model of a success. Copilot and the simulator are not converted yet: they return the model.
- **Every answer and live event the client gets is checked against the OpenAPI contract** (`tests/client/contract.py`): the transport checks each response by operation and status, the event listener each event by name, and the ingestor's integration tests each event it publishes. A test writes nothing for it.
- **A refusal does not raise.** A test asserts it: `assert response.status_code == HTTPStatus.FORBIDDEN`, `assert response.error == "forbidden"`. A 5xx other than a documented 503 raises `ServerError`. The two clients not converted yet raise `ApiError`, and their tests use `with refused(HTTPStatus.FORBIDDEN, "forbidden"):`. An invalid body for a validation test goes through `body=`. Headers are named parameters (`idempotency_key=`).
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
| The whole flight, abort and fly-to with the simulator | E2E UI `tests/e2e/ui/test_missions.py`, `tests/e2e/ui/test_commands.py` |

Then the same for `copilot` and the simulator's control API: phase 4b below.

### Phase 4b · Copilot and the simulator's control API (M to L)

The fleet API's move left two services with HTTP whose tests still call the app in process. The rules are the fleet API's: requests and events only, through `tests/client` and the layer's own fixture; a fault comes through a product seam or a fake of another service, never a patch; below E2E a test runs one Skyhaul service.

#### Copilot today

Counts are test functions (parametrized cases in brackets).

| File | Tests | How it runs today | Goes to |
|---|---:|---|---|
| `test_messages.py` | 82 (123) | Flask test client; the fleet API through `httpx.MockTransport`; Redis methods patched with `Mock` (`eval`, `set`, `getdel`, `delete`, `time`); `GeminiProvider` patched, and the tests read `model.parse.call_args`; settings through `monkeypatch.setenv` | **API layer**, except the two that send no request (below) |
| `test_access.py` | 11 | Flask test client, fleet through `MockTransport`, `redis.Redis.ping` patched; two tests read Flask's `g` | **API layer** |
| `integration/test_redis_acl.py` | 17 (18) | real Redis with the Compose ACL script: the ACL, budget windows on Redis `TIME`, the Pacific day, proposal expiry and one-time consume, memory with its TTL | stays **integration** |
| `test_dispatch.py`, `test_steps.py`, `test_context.py`, `test_snapshot.py`, `test_places.py`, `test_budgets.py`, `test_instruction.py` | 61 | functions, the fleet through `MockTransport` where needed | stay **unit** (`unit/` in phase 6) |
| `test_gemini.py` | 21 | the provider class against `tools/fake_llm` through a transport | stays **unit**: the provider's contract with the Interactions API |
| `test_edge.py` | 5 | `Edge.from_env` with `monkeypatch.setenv` | stays **unit**: reading the environment is the function under test |
| `test_eval_runner.py`, `test_redis_start.py` | 33 | the eval gates and the Redis start script | stay as they are |

Two tests of `test_messages.py` send no request: the verified global cap cannot be raised (`test_config_cannot_raise_verified_global_cap`) and a country list may not name a country Gemini cannot serve. They check that a bad setting stops the start, so they move to the unit tests of `CopilotConfig.from_env` in PR 1.

#### Copilot in the API layer

`services/copilot/tests/api/`, with its own conftest:

- **Copilot served** from `create_app` on `127.0.0.1:0`, called with the shared client (`tests/client/domains/copilot.py`, routes from `copilot-api.v1.json`).
- **Real Redis** from Testcontainers, with the ACL written by the same start script Compose runs, so copilot connects as its own `copilot` user. The container setup moves from `integration/test_redis_acl.py` to `services/copilot/tests/copilot_stack.py`, beside the tests and on the test path for both layers, as `services/api/tests/stack_support.py` is for the fleet API (the API layer may not import `tests/infra`).
- **The model** is `tools/fake_llm`, the scripted Interactions server E2E already uses, served on `127.0.0.1:0`, with copilot's model URL pointed at it. A test scripts the replies for its message: an answer, actions, a clarify, a refusal, or a 429/500/503. Scripts are global and keyed by the message text, so each test sends a message of its own, as E2E does (`tests/infra/copilot.py`).
- **The fleet API** is a fake fleet server (`services/copilot/tests/copilot_fakes/fake_fleet.py`): a small Flask app on `127.0.0.1:0` with per-test state that answers the fleet endpoints copilot calls: `GET /auth/me`, `GET /sandbox`, `GET /drones`, `GET /drones/{id}`, `GET /missions`, `GET /missions/{id}`, `GET /alerts`, `POST /missions` (a fly-to is a one-stop mission), `POST /drones/{id}/commands`, `POST /missions/{id}/start` and `POST /missions/{id}/abort`. A test can make it answer 401, 403, 404, 500, or a 302 with `Location`, as the access rules need. It records each request with its bearer and idempotency key. A self-test (`test_fake_fleet.py`) validates every answer the fake builds itself, 2xx or error, against `fleet-api.v1.json` for that operation and status, so the fake cannot drift from the fleet contract; an answer a test overrides is off the contract on purpose and is not checked. PR 2 serves the `GET` routes; the `POST` routes come with the message tests that need them. The fleet API is not served for real here: two Skyhaul services together is E2E, and `tests/e2e/api/test_copilot.py` already proves the real pair.
- **Identity**: copilot forwards the caller's bearer to the fleet and trusts its answer. The fake fleet maps each test's opaque bearer to the user and sandbox the test set up; no token is minted. Where a test reads Flask's `g` today (the owner set, or not set on a refusal), it checks the namespace the fake fleet then sees in copilot's next calls, or that no further call was made.
- **Logs**: what copilot logs (no user or model text, one line per call with its reason) is read from the served app's logger in the same process.

What moves: auth and sandbox checks, country and consent eligibility, the model's context, place and drone resolution, the rules fallback and "busy", retries and the global slot, the visitor and global limits with `Retry-After`, proposals and confirm (idempotency keys, the caller's token, another user's proposal, changed flight state, partial failures), memory and new chat, and the map point.

How the checks that look inside today are made over HTTP:

- **What the model received** (about 12 tests read `model.parse.call_args` or the history: the context's allowlisted fields and server times, no home point, memory, privacy, the map pin): `tools/fake_llm` records the input steps of each request, and a test reads them back for its message from the fake's control endpoint.
- **Memory keeps only types and IDs**: checked by the history the next model call carries, as the fake records it. The 15-minute TTL and six turns on the stored row stay in `integration/test_redis_acl.py`, which already covers them.
- **Redis down**: a stopped Redis container, or a config with a closed port, as the fleet API's readiness tests do. Today three tests fail one command each (`set` on a proposal save, `getdel` on confirm, `delete` on new chat); over HTTP that per-command distinction is dropped on purpose. Each endpoint gets one test that answers 503 with Redis down; for a message, the visitor budget check fails before the save is reached, and the answer is the same 503.
- **Limits**: the visitor limits (`VISITOR_LIMITS = (5, 30)`) become config values with those defaults, so a test can lower them. A limit is reached by using it up: a Gemini limit of 0 turns Gemini off instead of making chat "busy".

The minute and day windows themselves stay in `test_redis_acl.py`, on real Redis `TIME`.

#### Changes to `tools/fake_llm` (PR 2)

- **Reply sequences**: a list of replies per message, used in order, so a retry after a 500 or 503 gets the next reply (today a script is consumed on first use, and the retry would get `400 unscripted_message`).
- **A hang**, so copilot's `timeout` code can be produced. `unavailable` needs no change to the fake: a copilot whose model URL is a port nothing listens on gets it.
- **A record of requests** per message, read back from the control endpoint.

Its own tests (`test_gemini.py` and the E2E stack's use) keep passing.

#### Seams copilot needs (PR 1)

| Seam | Exists | Use |
|---|---|---|
| `create_app(transport=)` for the fleet client | yes | stays for unit tests; the API layer uses the fake fleet over HTTP instead |
| `create_app(config=)`, one `CopilotConfig` with `from_env()` | **yes** (PR 1) | the fleet URL; the Redis host, **port** (6379 by default, `REDIS_PORT`) and password; the model key, URL, name and **timeout** (8 s by default); the message limits, **visitor limits** (5 a minute and 30 a day by default) and countries; the edge. The API layer passes a config; nothing sets the environment |
| A model provider passed in | not needed | the model URL in the config points at `tools/fake_llm` |
| A clock | not needed | the windows are Redis `TIME` and the Pacific day; their edges stay integration (`test_redis_acl.py`) and unit (`test_budgets.py`) |

#### The simulator's control API

Today `unit/test_control_api.py` has 11 tests. Most call the control API through the Flask test client on a real board with no broker; the start refusal runs a subprocess, health and the fence case use `running_simulator` (the whole simulator in process, on fake connections), and stats builds a `Simulator` on `FakeBroker`. `integration/test_control_api.py` (2) runs the real subprocess on RabbitMQ and reads the telemetry: messages out, so it stays integration. The control API has `services/drone_sim/openapi.yaml`, but no routes in `tests/client`, and E2E's `tests/infra/sim/control.py` writes its paths.

- **Routes and client (PR 5):** the generator (`contracts/scripts/generate.py`) and its drift test (`tests/infra_tests/test_routes.py`) read only `contracts/openapi/*-api.v*.json`. They also read the simulator's YAML spec where it is, since the MCP server and the fleet API's sandbox tests read it there too, and `tests/client/routes.py` gets its routes. A `tests/client/domains/simulator.py` client (spawn, list, get, delete, faults, reset, stats, health) replaces the paths in `tests/infra/sim/control.py`, which builds on it.
- **API layer (PR 6)** (`services/drone_sim/tests/api/`): the simulator in process with its control API served on `127.0.0.1:0`, on a real RabbitMQ from Testcontainers, with the simulator's `clock=` seam. **9 tests move**: the token (401, nothing changed, never logged), health (503 degraded with RabbitMQ stopped), stats, 409 and 400, list, get, delete, reset and its namespace rules. Three need care:
  - getting a drone asserts its job's `next_due_in_s`; it holds only on the simulator's fake clock, passed through `clock=`;
  - stats counts commands for unknown drones; the test publishes such a command to the real broker instead of calling the consumer;
  - deleting a drone checks its jobs are gone; over HTTP that is a 404 for the drone and, with a broker listener and a fence, no more telemetry from it.
- **Stays unit (2):** the start refusals for an unset or short token (`SimConfig`), and the reset whose publisher fence cannot be confirmed: a real broker cannot be made to hold it, so it becomes a test of the reset function itself.

#### Order, one PR each, docs updated with each

1. **Done.** **Copilot seams:** `CopilotConfig` (with the Redis port, the model timeout and the visitor limits), `create_app(config=)`. No behavior change. Unit tests for `from_env` (`test_config.py`), including the two refusals that moved from `test_messages.py`; a config passed in is held to the same checks.
2. **Done.** **Copilot API harness and access:** `copilot_stack.py`, the fake fleet with its contract self-test, the `tools/fake_llm` changes, the conftest, a `test_layers.py` rule for `services/copilot/tests/api/` (from copilot only `create_app` and `CopilotConfig`); `test_access.py` moves.
3. **Done.** **Copilot messages, part 1:** eligibility, the model's context, resolution, the fallback, retries and limits (`test_eligibility.py`, `test_model_context.py`, `test_resolution.py`, `test_model_failures.py`, `test_limits.py`). Each test starts on an empty Redis and a model with no scripts (`DELETE /control/all`, new in `tools/fake_llm`), since the global model budget and the scripts are shared. Two checks change shape: a retry that succeeds is shown for a timeout and a 5xx, and the retry of an unreachable model, which cannot answer the second time, by its two attempts in the log; and the charge before each attempt is shown by failed attempts using up the global budget, not by the order of the Redis call and the model call.
4. **Done.** **Copilot messages, part 2:** proposals and confirm, memory, new chat and the map point (`test_proposals.py`, `test_memory.py`, `test_map_point.py`); `test_messages.py` is deleted. The fake fleet serves the writes copilot sends (create, start and abort a mission, a drone command), each checked against the contract like its reads, and refuses a launch whose expected flight state no longer holds, as the fleet does. A proposal that Redis cannot save is the message endpoint's one Redis-down test, as planned above. Memory's six turns are read from the history the model gets; the stored row's TTL stays in `test_redis_acl.py`.
5. **Done.** **Simulator routes and client:** the generator and `test_routes.py` read the simulator's spec, the domain client (`tests/client/domains/simulator.py`), `tests/infra/sim/control.py` on it. The simulator's operation ids gained a `simulator` prefix (`simulatorGetDrone`), since four of them (`healthz`, `listDrones`, `getDrone`, `deleteDrone`) were also the fleet's and a route constant is named after its operation. Its routes have an empty base: its server URL names a host, which the client's base URL carries.
6. **Done.** **Simulator API layer:** the conftest and the 9 control API tests (66 cases, `services/drone_sim/tests/api/test_control_api.py`); the fence case becomes a unit test of reset, beside the two start refusals. The RabbitMQ container moves to `sim_support/broker.py`, shared with the integration tests. Health is shown 200 on the session's simulator and 503 degraded on one whose broker address answers nothing, not by stopping the shared broker. With this PR, phase 4 is done.

The real model is not called by any of these. The Copilot evals against Gemini (`tests/evals/cases.json`) stay where they are, a separate scored set that runs daily on `main` (`copilot-evals.yml`).

### Phase 5 · E2E (M)

1. **Done.** Move server proofs from Playwright to E2E API: mission abort to home or to a new point and flown to COMPLETED (`tests/e2e/api/test_missions.py`), visitor-to-visitor 404, a restart that leaves the other visitor alone and the injected refusal (`tests/e2e/api/test_visitors.py`), refused refresh after sign-out (`tests/e2e/api/test_sessions.py`, moved earlier). The UI mission tests keep the page's part, on fake drones.
2. **Done**: 15 UI journeys, 7 of them on the real simulator; what the others proved is in [`e2e-plans/`](e2e-plans/README.md). Cut the UI suite toward 10 to 15 journeys. Drop the component-level checks the review names. A test goes only once each of its assertions is proven lower down; the missing ones are written first.
3. **Done** (#339). Make the "newest first" Logs tests independent of the API's own order.

### Phase 6 · Layout, CI and web (M)

Checked against the code and three runs of main on 2026-12-22 (`fecdab2`, `1651647`, `b0c773a`).

#### Where the integration job's time goes

The job takes 6.5 to 7 min against a baseline of 5. It is the slowest check of a pull request; the next one, E2E main, takes 3.5. Setup before the first test is about 35 s. Seconds per folder, containers included:

| Folder | Seconds |
|---|---|
| `api` (`tests/api` 171 to 186, `tests/integration` 11 to 15) | 182 to 201 |
| `drone_sim` (`tests/integration` 93 to 97, `tests/api` 5 to 8) | 98 to 105 |
| `copilot` 20 to 24, `ingestor` 19 to 22, `mcp_sim` 13 to 15, `contracts` 9 to 10, `fleet_core` 6 to 7 | 67 to 77 |

`services/api/tests/api/realtime/test_socket.py` alone takes 69 to 79 s.

#### Order, one PR each unless it says otherwise

1. **Done.** **Split the integration job in three, not per service.** Seven jobs would end no sooner than three, since `api` sets the time, and five of them would spend longer on setup than on tests.
   - The jobs are a matrix without `fail-fast`: `api`, `drone_sim` and the rest. The rest is chosen **by exclusion** (`pytest -m integration --ignore=services/api --ignore=services/drone_sim`), so the tests of a new service run without a change to the workflow.
   - **The required check keeps its name.** Branch protection requires `Integration · Testcontainers RabbitMQ, Postgres, Redis`; without a job of that name every pull request would wait forever. A last job takes the name. It runs with `if: always()` and has two passes: every part succeeded; or "Changed paths" succeeded, its answer is exactly `false`, and the parts were skipped. All else fails: a failed, cancelled or skipped part, a failed "Changed paths" job (which today skips the integration job, and a skipped job counts as passed), an empty answer.
   - Each part prints `--durations=25`, so the next item starts from numbers.
   - The review checklist (`pr-review/references/infra-ci.md`, "Test jobs") says one job per service. The same PR changes it.
   - Expected: about 4 min.
2. **Done.** **Make closing a test socket fast.** The durations of item 1 confirmed the cause. The client's reading thread and `close()` of `websocket-client` read the same socket; when the thread takes the server's close frame, `close()` waits 3 s for it in vain. A refused connect took 3.05 to 3.31 s each, and so did most teardowns with a listener, in `test_alerts.py` and `test_missions.py` too. The shared client (`tests/client/events/listener.py`) now waits 0.2 s. A socket the server ends still fails its listener, since that is heard by the reading thread, not by `close()`.
3. **Done.** **Merge the coverage and gate it.**
   - The Python job and the three parts each keep their coverage data as an artifact for 7 days, so that "Re-run failed jobs" still finds them. It holds paths and line numbers of a public repository, nothing of a run. The last integration job combines them, checks the floors and writes the table to the job summary. No outside service is used.
   - The last job then also needs the Python job. It judges the parts first, in a step of its own. If the Python job did not succeed, it says so and skips the floors: that job is required itself, so nothing gets through. If the Python job succeeded and data is missing, it fails and says which.
   - **Two sets of floors** in `scripts/coverage_floors.toml`: `[floors]` stays for the unit tests, which `make test` and the Python job check in every run, and `[merged]` is new. The merged floors are checked only when the integration tests ran: a change to `scripts/*.py` runs the Python job alone, and its coverage without the integration part would always be below them. Every change that runs the integration tests also runs the Python job; a test of `ci-changes.sh` holds that.
   - The merged floors are set from the first measured run, by the ratchet policy of the file. They are checked in CI only: `make check` runs no integration tests. The same PR changes `infra-ci.md`, which says the merged report is not gated.
   - **Only code that runs in pytest's own process counts.** The API, copilot and the ingestor do. The simulator that the integration tests start as a subprocess does not: its environment is built from nothing on purpose, and its unit tests already cover 92% or more.
4. **Done.** **Move the loose unit tests into `unit/`**: 15 files in `api`, 13 in `copilot`, 4 in `fleet_core`, and `contracts/tests/test_demo_area.py`, which the first version of this plan missed. Four are not unit tests of the service:
   - `api/tests/test_openapi_spec.py` compares the app with the spec, a contract test by the table above. It goes to `services/api/tests/contract/`, since `contracts/tests/` imports no service.
   - `copilot/tests/test_fake_fleet.py` and `test_eval_runner.py` test test code, and `test_redis_start.py` tests `deploy/redis/start.sh`. They need no infrastructure and move to `unit/` with the rest; a folder for three files is not worth it.

   Six files find the repository root by counting parents and go one level deeper. `choosing-tests` drops its interim home for unit tests.
5. **Close the gaps in "Done when"** found by this check:
   - `ingestor/tests/integration/test_ingestor.py` runs the real simulator beside the ingestor (`start_sim`), so a test below E2E runs two services. The test publishes the messages itself instead, from `contracts/examples/`. That the real simulator's telemetry arrives is E2E's.
   - `test_missing_queue_makes_the_ingestor_exit...` and the crash between flush and ack patch the ingestor (`INGESTOR_QUEUE`, `Flusher.flush`), and `api/tests/integration/conftest.py` replaces the app's config with `monkeypatch`. Each becomes an argument or a config value.
   - `api/tests/integration/test_trusted_edge.py` posts to a path through `app.test_client()`. It moves to `services/api/tests/api/edge/`, with a config of its own.
   - `drone_sim/tests/integration/test_control_api.py` and `test_faults.py` call the control API by literal paths. They stay integration, since they prove what the simulator then sends, and use the shared client's simulator domain (`tests/client/domains/simulator.py`).
   - Two tests sleep a fixed time: `api/tests/unit/test_commands_units.py` (0.6 s) and `drone_sim/tests/concurrency/test_reset_concurrency.py` (0.05 s). Each waits for an event or a moved clock instead.
   - `mcp_sim/tests/integration` runs the simulator beside the MCP server. This stays, as the one named exception: the server does nothing but drive a simulator. `pr-review/references/tests-automation.md` names it too.
   - Web: 25 lines in four view tests call the socket handlers directly (`handlers!.on…` and `handlers?.on…`: MissionsView 12, FleetView 10, DronesView 2, FeedbackView 1) instead of `fakeSocket.push`, and no web test compares the event names with the spec's `x-socketio` section.
   - `test_layers.py` checks imports of the API layer only. It also gets a check of `services/*/tests/integration`: no `test_client`, no `monkeypatch`, no literal path. That keeps the list closed.

   **Done** in two PRs, Python and web.
6. **Rename `tests/api` and `tests/ui` to `tests/e2e/api` and `tests/e2e/ui`**, last and alone. **Done.** About 290 lines in 97 files name them today: the imports of `tests/ui/infra`, which moves with its suite, the Makefile, `stress.yml` and `label-runs.yml`, `tools/stress.py`, `tools/flaky_quarantine.py` and `tools/quarantine_bot/`, `test_layers.py`, `count_tests.py`, the skills and the E2E plans. `tests/client`, `tests/infra`, `tests/infra_tests` and `tests/canary` stay. The quarantine bot and the Allure history know a test by its path, so both start again; that costs little while `tests/quarantine.yaml` is empty, so do it while it is. No other test PR may be open at the time. Not a blind replace: `../../tests/api` in `web/` is another folder, and docstrings under `services/` mean the API layer.

**Done** (#340 and the second PR): the web `fakeSocket.push(event, data)` helper (`web/tests/fake-socket.ts`; `renderComponent(..., { realtime: true })` opens the socket for a component that is not a view), and the store `apply*` calls in the 19 component test files that used them. What it left was item 5.

## Done when

- `services/*/tests/integration/` sends no request, except to the simulator's control API where the test reads the messages that follow. Test files in `services/*/tests/api/` import nothing from a service but `create_app`, `Config` and the models; their conftests may import more.
- No test outside E2E runs two Skyhaul services together, except `services/mcp_sim/tests/integration` (phase 6, item 5). `test_layers.py` checks this line and the one above.
- No test or domain method writes a path; every route has one domain method.
- Below E2E, integration and API-layer tests patch no production code, and no test waits a fixed time for a result: a poll ends when its condition holds. (A concurrency test may sleep briefly to let its threads interleave.) Unit tests may replace a collaborator.
- `api_support` is gone, and `services/*/tests/api/` imports nothing from `tests/infra`.
- The integration check, from its first job to its last, and the E2E rerun rate are not higher than before phase 1 (baseline: 5 min; 4 of the last 29 E2E runs had a rerun). On 2026-12-22: 7 min, and 2 of 55 runs.
