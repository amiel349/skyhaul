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

## Amendment (2026-12-24): a call returns an `ApiResponse`

A domain method returns one `ApiResponse` (`tests/client/response.py`): the status code, the error, detail and invalid fields of a refusal, and the validated model of a success (`.data`). A test asserts `response.status_code == 422`, which anyone who knows an HTTP client can read. A refusal no longer raises, so a framework test fails when a response is dropped. A 5xx other than a documented 503 still raises, so a rerun cannot hide a server bug. No credential header is kept, and the data is not printed by a failed assert.

This replaces a first version of the same day, in which an `operation` decorator gave each method two calls (one for the result, `.answer()` for the HTTP answer). It worked, but took too long to explain for what the tests need. The domains move over one PR at a time.

## Amendment (2026-12-24): one `skyhaul` object for people and parts

The API layer had two kinds of fixture: a client per role (`dispatcher`) and `skyhaul` for everything else. It was hard to explain why a test needs both. There was also a trap: the role fixtures always used the normal app, so a test that took `dispatcher` and `skyhaul_with_clock` would have talked to two apps.

Now `skyhaul` gives both. `skyhaul.dispatcher` is an `Actor`, as in E2E, and belongs to the app of its `skyhaul`. The parts (`seed`, `db`, `redis`, `events`, `sandboxes`) each do one job, and the class itself has no SQL, Redis or HTTP code. The clock and the sandboxes exist only on the environments that have them.

Considered and not chosen:

- **Keep both kinds of fixture.** It works and shows who acts in the arguments, but leaves two ways to get a user, and the trap.
- **Small fixtures only** (`database`, `events`). The most usual pytest style, but a fixture cannot follow an app that a test starts itself (`skyhaul_on`).

The cost: the arguments say less, and a person signs in on first use. So a test takes its people on its first line. The rules are in the `api-tests` skill. Every folder has moved over, and the role fixtures are gone.
