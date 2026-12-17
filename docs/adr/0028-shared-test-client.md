# 0028 · One test client, in its own package, and the E2E database mocker

Status: accepted · 2026-12-17

Design: [`docs/architecture/test-architecture.md`](../architecture/test-architecture.md), phase 2. Amends [ADR 0021](0021-e2e-test-framework.md), which made `tests/infra` the E2E framework core, and builds on [ADR 0004](0004-test-isolation.md).

## Context

Two clients describe the same HTTP API in tests: `services/api/tests/api_support` (Flask test client, raw responses) and `tests/infra/api` (httpx, typed models). Every endpoint change is written twice, and the two can disagree.

The obvious fix, "the API layer uses the E2E client", would make `services/*/tests/api/` import `tests/infra`. That package is the E2E framework: it knows the deployed stack, fake drones, the simulator and the browser's fixtures. An API-layer test below E2E must not be able to reach any of that (it runs one Skyhaul service and no simulator).

The client itself needs very little from the rest of `tests/infra`: `Secret` and `Redactor` (130 lines, standard library only), `FrameworkLog` (48 lines) and a 33-line `Actor`.

## Decision

1. **One client, in `tests/client`.** It holds the httpx transport, the typed models, one domain class per API domain, the routes and event names generated from the OpenAPI spec, `ApiError` and `refused`, the edge probes, and the redaction helpers it needs. It imports nothing from `tests/infra`, `tests/ui`, Playwright or a service package. `tests/infra` and the API layer both depend on it; it depends on neither.
2. **The API layer has its own fixture.** `services/<svc>/tests/api/conftest.py` defines a `skyhaul` fixture of its own: actors and `api` built from `tests/client`, the app served from `create_app` on `127.0.0.1:0`, its own database access and the broker command listener. It has no drones, simulator or browser. It imports nothing from `tests/infra`. The E2E `skyhaul` (and the UI one) stay in `tests/infra` and `tests/ui/infra`. A test reads the same in every layer; its folder and the annotation say which.
3. **The E2E data mocker, for Postgres and Redis.** The mocker is real database clients: it inserts mock data into the real Postgres of the E2E stack, and inserts or removes keys in its real Redis. It is not a mock of either. Checking data stays with the named read queries (`skyhaul.db.postgres`, `skyhaul.db.redis`). E2E may use the mocker (`tests/infra/db/mocker.py`, named methods) for state no endpoint or fake drone can create, or that would cost real minutes to reach. A test never writes SQL or a raw Redis command, a Redis key it touches belongs to the test's own namespace (a stray write races the ingestor, issue #149), and the mocker is not used against a deployed environment. It is built when the first real case needs it. This replaces the E2E rule "never write to the database to set a test up", which stays true for everything the mocker does not name.
4. `test_layers.py` enforces the dependency directions: `tests/client` imports no other test package; `services/*/tests/api/` imports nothing from `tests/infra` or `tests/ui`.

## Consequences

- An endpoint change is one domain method and one generated route, for the API layer and for E2E.
- `api_support` is deleted when the last API domain has moved (phase 4).
- The client's dependencies (httpx, pydantic, the Socket.IO client) must install in the integration CI job without the Playwright part of the `e2e` group. Phase 2 splits the dependency group.
- Moving the client touches about 50 imports in `tests/`. It is mechanical, and its own PR.
- A mocker insert can put E2E in a state the product cannot reach. Each mocker method states why it is needed, and a reviewer checks that the state is one the product could produce.
