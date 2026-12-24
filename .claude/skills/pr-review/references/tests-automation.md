# Tests and automation

Applies to `tests/**`, `**/tests/**`, `web/**/*.spec.ts` and `web/**/*.test.ts`. The test infrastructure is the centerpiece of this project; review it with the same rigor as product code. See ADR 0004.

## The pyramid
- Each behavior is proven at the lowest layer that can prove it: unit, then contract, the API layer or integration, API E2E, and UI E2E last. The `choosing-tests` skill has the decision order; a test at a higher layer than needed, or the same rule proven at several layers, is should-fix.
- A new UI E2E test needs a reason it cannot live lower. UI E2E covers critical dispatcher journeys only.
- Every acceptance criterion maps to at least one test, and the test name says which behavior it proves.

## Test quality
- One behavior per test. Arrange, act, assert are visible. No logic (loops, ifs) in the test body unless it is a parametrized table.
- Assertions check the outcome the user or caller sees, specific values, not just "no exception" or "status is truthy".
- A test must be able to fail. Mocking the unit under test, or asserting on the mock's own return value, proves nothing.
- Failure paths are tested, not only the happy path: NACK, timeout, permission denied, invalid input, link loss.
- Parametrize instead of copy-pasting near-identical tests.
- No `try`/`except`/`finally` in a test body: cleanup is a `yield` fixture, an expected error is `pytest.raises`. `make test-infra` refuses one in any test of the repository, so a new one is blocking.

## Waiting and time
- No `time.sleep`, `page.wait_for_timeout` or fixed delays. Wait on a condition with a timeout: UI state, a telemetry message, an event. A sleep that stands for "nothing else happened" is replaced by a fence. A new sleep in a test is blocking.
- Periodic and timeout behavior is proven on a controlled clock: `FakeClock` (`skyhaul_fleet_core.clock`), at every layer below E2E.
- Timeouts are explicit and justified, not inflated to hide slowness.

## Isolation and parallelism
- Tests run in parallel with pytest-xdist and in any order. No shared mutable state, no dependence on another test's data.
- Each worker uses its own namespace (tenant and drone IDs). Fixtures reset the simulator namespace before each test.
- Test data is created through builders and the public API, not by writing to the database behind the API (except in DB-level integration tests).
- Fixtures clean up after themselves, or rely on namespace reset, never on test order.

## Framework layers
- For anything under `tests/`, review against the `e2e-tests` skill and its checklist: locators classes, panels without the `Page`, tests in suites that run in any order, no component-level E2E checks.
- Clients (API, simulator control, WebSocket) → page and component objects → flows → fixtures → tests. Layers don't skip each other.
- Page objects expose user actions and don't contain assertions. Locate by role and label first, then `data-testid`.
- No CSS or XPath selectors tied to layout or styling.
- Failure scenarios are set up through the simulator control API, never through the shared message interface.

## Integration tests
- Real dependencies through Testcontainers (Postgres, RabbitMQ, Redis), not mocks, for code whose correctness depends on them.
- Containers are started once per session and isolated per test by namespace or transaction.
- They call the production function or class directly, for what a request cannot show (migrations, constraints, DB roles, indexes, confirms, redelivery, expiry, races). One that builds or serves the Flask app, or sends any request, is in the wrong layer: blocking for a new test, should-fix for a moved one. One exception: the simulator's integration tests drive it through its control API, with the shared client (`SimulatorApi`), to read the messages it then sends.
- An endpoint's rules (status, permission, validation, isolation) asserted here belong to the API layer: should-fix.

## API-layer tests (`services/*/tests/api/`)
- The shape of a test, who acts, and where data and helpers go: the `api-tests` skill. SQL in a test body, or a helper added to `Skyhaul` itself, is should-fix.
- Requests and events only, through the `tests/client` client and the layer's own `skyhaul` fixture. A service import other than `create_app` and `Config`, or any import from `tests/infra` or `tests/e2e/ui`, is blocking.
- No path, URL or HTTP verb in a test: it calls domain methods. A literal path in a test or a domain method is blocking: the method uses the `tests/client/routes.py` constant. A new endpoint without a domain method is should-fix.
- A fault comes from a product seam (`create_app` argument, `Config` value). A `monkeypatch` of production code, the Flask test client or `app.extensions` in a new test is blocking. A missing seam is added to the product in the same PR.
- Auth through `/auth/login` or `/auth/visitor`. A minted token is blocking.
- Expected answers are written in the test or read from a contract (the spec's `x-permission`), never from production code such as `has_permission`: blocking.
- No other Skyhaul service runs (ingestor, simulator). A module that starts one is blocking for a new test. The command the API publishes is read with the broker listener (plan phase 2); until it exists, through the API (`GET /commands`).
- A new test is never added to a file that also calls service functions, patches code or runs another service: should-fix.

## Below E2E, one service
- A test outside `tests/e2e/api` and `tests/e2e/ui` that runs two Skyhaul services together is E2E in disguise: blocking when new, should-fix when it exists. One exception: `services/mcp_sim/tests/integration` runs the simulator, because the MCP server does nothing but drive one. `tests/infra_tests/test_layers.py` checks both.

## Evidence and flakiness
- On failure: trace, screenshot and logs filtered by `correlation_id` are attached to the report.
- Evidence is scrubbed of auth headers, cookies and tokens before upload. Unscrubbed evidence is blocking.
- A fix of a flaky test, or a removal from quarantine, links a green stress run (`make stress`, or the `Stress test` workflow). Missing is should-fix.
- A test that passes on rerun is recorded as flaky. Retries that hide failures without recording them are blocking.
- Skipped tests carry a reason and a linked issue. A new `skip` without one is should-fix.

## CI for tests
- New suites are wired into CI and run on every PR or on a stated schedule.
- Retries only in E2E. A rerun or retry plugin below E2E is blocking.
- Coverage gates are not lowered to make a PR pass.

## Web component tests
- A server push reaches a component through the socket fake, not a store's `apply*` method: should-fix in a new or changed test.
