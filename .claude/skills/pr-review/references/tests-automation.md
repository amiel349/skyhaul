# Tests and automation

Applies to `tests/**`, `**/tests/**`, `web/**/*.spec.ts` and `web/**/*.test.ts`. The test infrastructure is the centerpiece of this project; review it with the same rigor as product code. See ADR 0004.

## The pyramid
- Each behavior is proven at the lowest layer that can prove it: unit, then contract, integration, API E2E, and UI E2E last. The `choosing-tests` skill has the decision order; a test at a higher layer than needed, or the same rule proven at several layers, is should-fix.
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
- No `time.sleep`, `page.wait_for_timeout` or fixed delays. Wait on a condition with a timeout: UI state, a telemetry message, an event.
- Periodic and timeout behavior is unit-tested on a controlled clock.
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
- They call the production function or class directly. An integration test that builds the Flask app, uses `api_support`, a test client or a Socket.IO client, or sends any request, is in the wrong layer: should-fix, blocking when the PR adds it.
- No module runs another service (the ingestor, the simulator) beside the code under test with state shared across tests. That is system E2E: should-fix.

## API-layer tests (`services/api/tests/api/`)
- Every endpoint rule (status code, body, permission per role, validation, isolation, rate limit, audit, push room) is proven here, through `api_support`, with real Postgres, Redis and RabbitMQ.
- Production imports are only `create_app` and config types. Importing a service function, `sqlalchemy`, `redis` or `pika`, or using `monkeypatch` or `db_session` in a new API-layer test is blocking.
- A fault comes from a named seam in `api_support/faults.py`, a `yield` fixture that names the hook it uses. An inline patch of production code is blocking.
- Expected values are written in the test or come from a table a unit test pins (`api_support/expected.py`), never from production code such as `has_permission`.
- Setup goes through the API or a named `api_support/seed.py` helper; reads of what was stored go through named `api_support/stored.py` queries.
- **Transition:** `services/api/tests/api/` and the `faults`, `seed`, `expected` and `stored` modules do not exist until phases 2 and 3 of `docs/architecture/test-layers-refactor.md`. Until then a new endpoint test goes in a new HTTP-only file under `services/api/tests/integration/` and may use `db_session` and the existing fixtures for setup; the seam, seed and `stored` rules above apply once those modules exist. Calling service code as the thing under test, or taking expected values from production code, is blocking now. Existing mixed files may stay, but a PR must not add tests to them. See `choosing-tests` (layer boundaries).

## Evidence and flakiness
- On failure: trace, screenshot and logs filtered by `correlation_id` are attached to the report.
- Evidence is scrubbed of auth headers, cookies and tokens before upload. Unscrubbed evidence is blocking.
- A fix of a flaky test, or a removal from quarantine, links a green stress run (`make stress`, or the `Stress test` workflow). Missing is should-fix.
- A test that passes on rerun is recorded as flaky. Retries that hide failures without recording them are blocking.
- Skipped tests carry a reason and a linked issue. A new `skip` without one is should-fix.

## CI for tests
- New suites are wired into CI and run on every PR or on a stated schedule.
- Coverage gates are not lowered to make a PR pass.
