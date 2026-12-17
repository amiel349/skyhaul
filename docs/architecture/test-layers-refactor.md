# Test layers refactor

Status: proposed · 2026-12-17 · from the review in [`docs/reviews/2026-12-test-architecture-review.md`](../reviews/2026-12-test-architecture-review.md)

## Why

Each test layer should prove one kind of thing and touch only what that kind needs. Today two layers are mixed. `services/api/tests/integration/` holds both tests that call production functions against real infrastructure and tests that send HTTP requests to the API. Of its 20 files, 3 call production functions and send no request (one of them still borrows a helper from `api_support`), 4 send requests and call no service code (but write to the database directly for setup), and 13 do both. Some of those also run the ingestor or the simulator, which makes them small end-to-end suites. No check stops this, so the layers blur a little more with every PR.

The goal is a layer that can be read from the path, a rule for what each layer may touch, and a check in `make test-infra` that enforces the rule.

## The layers and their boundaries

| Layer | Folder | Touches | Proves | Must not |
|---|---|---|---|---|
| **Unit** | `services/<svc>/tests/unit/`, `contracts/tests/unit/` | nothing outside the process | one function, class or handler: rules, state machines, the role table, codecs | start a container, open a socket, or carry the `integration` marker |
| **Integration** | `services/<svc>/tests/integration/` | **production functions and classes called directly**, with real Postgres, Redis or RabbitMQ (Testcontainers) | queries, migrations, constraints, indexes, publisher confirms, consumer acks and redelivery, Redis expiry and ACLs, the sandbox reaper | build the Flask app, use `api_support`, a test client, a Socket.IO client or any HTTP request |
| **API** | `services/api/tests/api/<domain>/` | **only the service's HTTP and Socket.IO interface**: the app built in process from `create_app`, with real Postgres, Redis and RabbitMQ, through `api_support` | every endpoint: status codes, bodies, permissions per role, validation, tenant and visitor isolation, idempotency, rate limits, audit entries, pushes to the right rooms | call a service function as the thing under test, patch production code, ask production code for the expected answer, or write to Postgres, Redis or the broker itself |
| **System E2E (API)** | `tests/api/` | the deployed stack over HTTP, fake drones and the simulator | a flow across services: API → broker → drone → ingestor → stores → push | check one endpoint's rules (that is the API layer) |
| **System E2E (UI)** | `tests/ui/` | the deployed stack and a browser | happy paths and critical journeys only | check labels, enabled controls or per-role visibility (that is a component test) |
| **Web component / web unit** | next to the `.vue` / the source file | the browser or jsdom, MSW fakes | unchanged: see `web-component-tests` | unchanged |

### Rules of the API layer, in detail

- **Allowed production imports:** `create_app`, `Config` and the other settings types. Starting the service is not testing it. Nothing else from `skyhaul_api`, `skyhaul_fleet_core` or `skyhaul_ingestor`.
- **Faults come from named seams in `api_support`**, never from `monkeypatch` in a test. Examples: `faults.fail_next_flush()`, `faults.broker_outcomes(CONFIRMED, EXPIRED)`, `faults.restart_after_session_add()`, `faults.heartbeat_timeout(0.5)`. A seam is written once, has a docstring naming the production hook it uses, and cleans up after itself as a `yield` fixture.
- **Expected values are written in the test** or come from a fixed table, never from production code. The permission matrix takes its expected answers from a table in `api_support` that mirrors `test_auth_units.py:99-111`. A unit test proves that the two tables agree.
- **Setup goes through the API**, or through a named seed helper in `api_support` for data no endpoint can create (a user, a drone's live state in Redis, a sandbox row). A test never writes to Postgres, Redis or the broker itself.
- **Reads that check what was stored** use named read-only queries in `api_support`, as the E2E framework's `skyhaul.db` does. They never use production key builders or repositories.
- **No other service runs.** The ingestor and the simulator do not run in the API layer. A test that needs them is system E2E (`tests/api`) or belongs to that service's own integration tests.

### Rules of the integration layer, in detail

- It calls the production function or class under test directly: `removal_candidates(...)`, `broker_init.run(...)`, `Reaper(...)`, `service.start(...)`, the ingestor's `run`.
- It may build its own inputs with production builders and models, because those are the code under test.
- It asserts on what the real dependency holds: rows, keys, queue depth, confirms, an `EXPLAIN` plan.

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | The **folder is the layer**. The domain is a subfolder within the layer (`api/missions/`, `integration/sandboxes/`). | The folder decides what a test needs to run, and the path can be checked by code. |
| D2 | The API layer runs the **app in process** (`create_app` plus a Flask test client) with real Postgres, Redis and RabbitMQ. | It keeps fault injection, which a container cannot offer. The shipped image is still proven by the edge probes in `tests/api/test_http_edge.py`. |
| D3 | **Keep the `integration` marker, defined as "needs Docker".** The API layer carries it too. | `make test-integration` and the CI job (`.github/workflows/ci.yml:155`, `label-runs.yml:37`) run unchanged. The marker's description is updated. |
| D4 | **`api_support` stays the API layer's own support package**, and the E2E framework (`tests/infra`) stays separate. Neither imports the other. | Isolation between layers. The cost is two client sets for one API; option D below removes that later if needed. |
| D5 | **Cross-service flows live in `tests/api`** (system E2E), not in the API layer and not in Playwright. | Command outcomes (ACK, NACK, timeout, link loss) are critical and cheapest to prove without a browser. |
| D6 | **A check in `make test-infra` enforces the boundaries**, with an allowlist of today's violations that may only shrink. | The pattern already exists (`tests/infra_tests/test_no_try_in_tests.py`), and a rule without a check fades. |

## Open decisions (the owner's)

| # | Question | Options | Recommendation |
|---|---|---|---|
| O1 | Rename the system E2E folders? | Keep `tests/api` and `tests/ui`, or move them to `tests/e2e/api` and `tests/e2e/ui` | Rename, in its own PR, after phase 4. `tests/api` beside `services/api/tests/api` invites confusion. Cost: Makefile, CI, quarantine ids (the bot's flaky history restarts), the `e2e-tests` skill, README counts. |
| O2 | One API client set? (review option D) | Keep `api_support` and `tests/infra/api/domains` separate, or generate both from the OpenAPI spec with two transports | Keep separate until drift causes a bug. Revisit if a route change needs edits in both more than twice a milestone. |
| O3 | Where do the compose and `.env.example` checks in `test_infra.py` go? | Integration (they need the Docker CLI), or a `deploy/tests/` folder | `deploy/tests/`, marked `integration`: they test deployment files, not the API. |
| O4 | Apply the API layer to the other HTTP interfaces? | The simulator control API (`drone_sim/tests/integration/test_control_api.py`) and the MCP server | Yes, in phase 6, with the same rules. |

## Phases

Each phase is one or more small PRs that keep `make check`, `make test-integration` and `make e2e` green. Nothing is deleted without a replacement.

### Phase 0 · Reliability first (from the review)

| Change | Effort |
|---|---|
| `VisitorAccess.bearer()` and `.user` wait for the token with `Timeouts.event` instead of raising (`tests/ui/infra/visitor_access.py:50-63`) | S |
| File an issue for `POST /api/v1/sandbox -> 500` (E2E run 49495716496). Make a 5xx answer during an E2E test a failure that is not retried, or list it in the results ledger | S |
| `SimProcess.logs()` skips an unterminated last line, and stderr gets its own file (`services/drone_sim/tests/integration/conftest.py:120-122`, `:168`) | S |
| Close one of #155 and #310 (the same heartbeat test) | S |

### Phase 1 · The rule and its check

1. Update the skills (`choosing-tests`, `e2e-tests`, `pr-review/references/tests-automation.md`) and `CLAUDE.md`. **Done in the PR that adds this plan.**
2. Add `tests/infra_tests/test_layer_boundaries.py`. It parses every test module with `ast` (as `test_no_try_in_tests.py` does) and fails when:
   - a file under `*/tests/unit/` uses Testcontainers or the `integration` marker;
   - a file under `*/tests/integration/` imports `api_support`, `create_app`, `flask.testing`, `socketio`, `httpx` or `requests`;
   - a file under `*/tests/api/` imports anything from `skyhaul_api`, `skyhaul_fleet_core` or `skyhaul_ingestor` except `create_app` and config types, imports `sqlalchemy`, `redis` or `pika`, or asks for the `monkeypatch` or `db_session` fixture;
   - a file under `tests/api/`, `tests/ui/` or `tests/infra/` imports a service package (`skyhaul_api`, `skyhaul_ingestor`, `skyhaul_drone_sim`), or anything from `skyhaul_fleet_core` other than its `keys`, `namespaces` and `live_state` read helpers. `skyhaul_contracts` is allowed: the fake drone speaks the contract.
3. Seed `tests/infra_tests/layer_boundaries_allowlist.txt` with today's violations, one `path: rule` per line. The check also fails on an allowlist entry that no longer violates, so the list can only shrink.

Effort: S.

### Phase 2 · Layout, with no test changes

1. Move the loose unit tests into `unit/`:
   - `services/api/tests/test_*_units.py` (9 files) → `services/api/tests/unit/`, dropping the `_units` suffix
   - the other loose API tests: `test_auth_limits_config.py`, `test_client_ip.py`, `test_config.py`, `test_errors.py`, `test_health.py` → `services/api/tests/unit/`; `test_openapi_spec.py` → `services/api/tests/contract/` (it is a contract test by `choosing-tests`' table)
   - `services/copilot/tests/test_*.py` (13) → `services/copilot/tests/unit/`
   - `services/fleet_core/tests/test_*.py` (2) → `services/fleet_core/tests/unit/`
2. Create `services/api/tests/api/` with domain folders and its own `conftest.py`. The shared stack fixtures move to `services/api/tests/conftest.py`, so both layers use them.
3. `git mv` the four files that call no service code: `test_feedback.py`, `test_session_refresh.py`, `test_telemetry.py`, `test_readyz.py`. Their direct database and Redis writes stay on the allowlist until phase 3 replaces them.
4. Check that `scripts/coverage_floors.toml`, `scripts/count_tests.py` and the `pythonpath` in `pyproject.toml` still find everything.

Effort: S.

### Phase 3 · Seams and seeds in `api_support`

Add `api_support/faults.py` (named fault fixtures), `api_support/seed.py` (users, drones, live state, sandbox rows), `api_support/expected.py` (the permission table) and `api_support/stored.py` (read-only queries). Each is introduced together with the first test that needs it, in the per-file work of phase 4.

Effort: M, spread over phase 4.

### Phase 4 · Split the mixed files

One PR per row, or a few rows per PR. "Kind" refers to the review's list: (b) production code computes the expected value, (c) production code or direct writes do the setup, (d) a production function is the thing tested inside an HTTP file, (e) production code is patched to inject a fault.

| File (today) | Goes to | Work (kinds; `db` = direct `db_session` uses, `mp` = `monkeypatch` uses) |
|---|---|---|
| `test_alert_removal_storage.py` | `integration/alerts/` | none: function-level, `db_session` is allowed here |
| `test_broker_init.py` | `integration/broker/` | move `api_support/broker_management.py` (it reads RabbitMQ's management API, not ours) into its own `broker_support` module, used by both layers |
| `test_infra.py` | Redis check → `integration/infra/`; compose and env checks → see O3 | split |
| `test_readyz.py` | `api/health/` (moved in phase 2) | none: `Config` is allowed |
| `test_feedback.py` | `api/feedback/` (moved in phase 2) | (c) db 19 → `seed`; `sqlalchemy` reads → `stored` |
| `test_session_refresh.py` | `api/auth/` (moved in phase 2) | (c) db 19, including direct `UPDATE`s → `seed`, or the admin API where one exists |
| `test_telemetry.py` | `api/fleet/` (moved in phase 2) | (c) db 8 and a Redis `hset` → `seed.live_state(...)` |
| `test_alert_removal.py` | `api/alerts/` | (e) mp 2, the `events.push` patch → a `pushes` recorder seam, or a real Socket.IO client as in `test_realtime.py`; (c) db 28 → `seed`, `stored` |
| `test_auth_and_registry.py` | `api/auth/`, `api/fleet/`, and `api/permissions/test_permission_matrix.py` | (b) `has_permission` → `expected` table; (e) mp 6, the `verify_password` and `Session.flush` patches → `faults`; (c) db 22 → `seed`, `stored` |
| `test_namespace_isolation.py` | `api/permissions/` | (b) `has_permission` → `expected`; (c) `access_claims`, `issue_token`, `geo.new_namespace` and db 10 → sign-in and `seed` helpers |
| `test_visitor_sessions.py` | `api/auth/` | (e) mp 4, the `auth_routes` patch and the config override → `faults` and a config fixture; (c) db 18 and Redis → `seed`, `stored` |
| `test_trusted_edge.py` | `api/edge/` | (e) mp 2, the config override → a fixture that builds the app with that `Config`; (c) db 4 → `seed`; header names written in the test, not imported |
| `test_logbook.py` | `api/logbook/` | (c) `geo.new_namespace` and db 63 → `seed` |
| `test_realtime.py` | `api/realtime/` | (c) `issue_token` → sign-in helper, db 9 → `seed`; (e) mp 6, the `SessionRegistry.add` patch and sandbox switch-on → `faults` and a config fixture |
| `test_sandboxes.py` | `api/sandboxes/` | (e) mp 6, `_heartbeat_timeout_s` and the sandbox switch-on → a config value or `faults`; (b) `FAULT_BODIES` → written in the test; (c) db 70 and Redis → `seed`, `stored` |
| `test_sandbox_faults.py` | `api/sandboxes/` | (b) Redis key pattern → `stored` query; (c) db 10 → `seed` |
| `test_sandbox_races.py` | the `Reaper` part → `integration/sandboxes/`; the HTTP part → `api/sandboxes/` | split (d); (c) db 12 in the HTTP part → `seed` |
| `test_conditional_launch.py` | `api/missions/` | (e) mp 4, the `live_states` and `publisher.submit` patches → `seed.live_state` and `faults.broker_outcomes`; (c) db 7 → `seed`, `stored` |
| `test_commands.py` | HTTP and publisher cases → `api/commands/`; cases that run the ingestor (late ACK beats TIMED_OUT, a NACK never moves a command backwards) → `services/ingestor/tests/integration/` or `tests/api` | split; (c) raw broker publishes and row writes leave the API layer; (e) mp 2, the `publisher.submit` counter → `faults`; replace the `sleep(1.0)` at `:336` with a fence |
| `test_missions.py` | HTTP cases → `api/missions/`; the direct `service.<move>` call at `:799` → `integration/missions/`; the cases that fly drones on the module-wide simulator and ingestor → `tests/api` (system E2E) | split (d); this also removes the shared running simulator behind #305 and #311; replace the `sleep(1.0)` at `:496` with a fence |

The counts are from `main` at 520f169. The phase-1 allowlist is the exhaustive list; this table names the main work per file.

Effort: M to L in total, about 15 PRs. Every PR removes its rows from the allowlist.

### Phase 5 · System E2E and Playwright

1. Move server-side proofs from Playwright to `tests/api`: mission abort with return home, visitor-to-visitor 404, refused refresh of a signed-out session. A viewer's 403 on a command is an endpoint rule and stays in the API layer (the permission matrix).
2. Cut the Playwright suite toward about 15 journeys. Drop or move down the component-level checks named in the review (`test_console_pages.py:92`, `:153`; `test_visitor_simulation.py:90-93`, `:198-203`; `test_commands.py:169-171`; label checks in `test_alerts.py:25`, `:77`), and bring the `real_sim` set back to the size the skill names.
3. Make the "newest first" Logs tests independent of the API's own order (`test_console_pages.py:107`, `:119`).
4. Update `docs/architecture/e2e-plans/` with the real counts, and add a "where it is tested" row per domain that covers unit, integration and the API layer as well as E2E.

Effort: M.

### Phase 6 · Optional

- O1: rename to `tests/e2e/api` and `tests/e2e/ui`.
- O4: the same API-layer rules for the simulator control API and the MCP server.
- Web: route component-test pushes through a `fakeSocket.push` helper instead of `store.apply*` (19 files), and remove the CSS-class queries. This is the review's component-layer finding; it is not part of the Python layer split.

## Done when

- The allowlist in `tests/infra_tests/` is empty.
- No file under `services/api/tests/integration/` sends a request, and none under `services/api/tests/api/` imports service code beyond the app factory and config.
- No test outside system E2E runs the simulator or the ingestor together with the API.
- `choosing-tests` describes the layers as they are, with no transition note.
- CI: green on three consecutive runs of `CI` and `E2E` after the last phase-4 PR. Report suite time per layer before and after.
