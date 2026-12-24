# 0028 · One test client, in its own package, and E2E database writes

Status: accepted · 2026-12-17

Design: [`docs/architecture/test-architecture.md`](../architecture/test-architecture.md), phase 2. Amends [ADR 0021](0021-e2e-framework.md), which made `tests/infra` the E2E framework core, and builds on [ADR 0004](0004-test-isolation.md).

## Context

Two clients describe the same HTTP API in tests: `services/api/tests/api_support` (Flask test client, raw responses) and `tests/infra/api` (httpx, typed models). Every endpoint change is written twice, and the two can disagree.

The obvious fix, "the API layer uses the E2E client", would make `services/*/tests/api/` import `tests/infra`. That package is the E2E framework: it knows the deployed stack, fake drones, the simulator and the browser's fixtures. An API-layer test below E2E must not be able to reach any of that (it runs one Skyhaul service and no simulator).

The client itself needs very little from the rest of `tests/infra`: `artifacts/redaction.py` with `Secret` and `Redactor` (130 lines, standard library only), `artifacts/framework_log.py` with `FrameworkLog` (48 lines, imports only `Redactor`) and `actor.py` with `Actor` (33 lines, imports only the client). All three move with it.

## Decision

1. **One client, in `tests/client`.** It holds the httpx transport, the typed models, one domain class per API domain, the routes and event names generated from the OpenAPI spec, `ApiError` and `refused`, the edge probes, and what it needs from `tests/infra` today: `Secret` and `Redactor`, `FrameworkLog` and `Actor`. It imports nothing from `tests/infra`, `tests/e2e/ui`, Playwright or a service package. `tests/infra` and the API layer both depend on it; it depends on neither.
2. **The API layer has its own fixture.** `services/<svc>/tests/api/conftest.py` defines a `skyhaul` fixture of its own: actors and `api` built from `tests/client`, the app served from `create_app` on `127.0.0.1:0`, its own database access and, with the first command test, the broker command listener. It has no drones, simulator or browser. It imports nothing from `tests/infra`. The E2E `skyhaul` (and the UI one) stay in `tests/infra` and `tests/e2e/ui/infra`. A test reads the same in every layer; its folder and the annotation say which.
3. **E2E database writes, through the clients that exist.** `tests/infra/db` already holds real Postgres and Redis clients with named read queries (`skyhaul.db.postgres`, `skyhaul.db.redis`); there is no separate mocker. When a test needs state no endpoint or fake drone can create, or that costs real minutes to reach, the PR adds a named write method to those classes: an insert into the real Postgres, or an insert or removal of a Redis key (neither database is mocked). Nothing is built until a case needs it. The rules:
   - **A separate connection.** Writes use their own write-capable connection and settings, which only `tools/e2e_stack.py` sets, and the client refuses to start unless the host is a loopback address. The read-only session stays the default, so a test that only checks data cannot write, and a run pointed at a deployed environment cannot.
   - **Named methods only.** A test never writes SQL or a raw Redis command. Each method says why it exists.
   - **A Redis key no running service writes for that test.** A key in the test's own namespace is not enough: the ingestor writes `drone:<id>` for any drone of the namespace, so a write beside a fake drone or the simulator races it (issue #149). A drone with no telemetry source, or a key the ingestor never writes, is fine.
4. `test_layers.py` enforces the dependency directions: `tests/client` imports no other test package; `services/*/tests/api/` imports nothing from `tests/infra` or `tests/e2e/ui`.

## Consequences

- An endpoint change is one domain method and one generated route, for the API layer and for E2E.
- `api_support` is deleted when the last API domain has moved (phase 4). Done: the flying mission tests were its last users.
- The client's dependencies (httpx, pydantic, the Socket.IO client) must install in the integration CI job without the Playwright part of the `e2e` group. The PR that adds the API layer's first fixture (phase 2, step 4) splits the dependency group, because nothing needs it before then.
- Moving the client changes 93 import lines in 52 files outside the package, and 9 mentions in Markdown. It is mechanical, and its own PR.
- A write method can put E2E in a state the product cannot reach. Each method states why it is needed, and a reviewer checks that the state is one the product could produce.

## Amendment (2026-12-24): one method, two ways to call it

A fleet domain method describes its request (`tests/client/answer.py`), and the `operation` decorator gives it two calls: `method(...)` returns the result and raises on a refusal, as before, and `method.answer(...)` returns the HTTP answer. This replaces adding a special method or result type for each thing a test wants to see. An `Answer` follows the secret rules of `ApiError`: no credential header, cookies by name only, a refusal's body only as its code, field names and `mentions()`. A 5xx other than a documented 503 raises from `answer()` too, so a rerun cannot hide a server bug. Plan: [`api-test-simplification.md`](../architecture/api-test-simplification.md).
