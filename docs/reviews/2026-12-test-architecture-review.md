# Test architecture review, December 2026

Read-only audit of the Skyhaul test suite. Scope, in order: UI E2E, API E2E, integration, component.

**Baseline.** `origin/main` at `520f169` (2026-12-16). File and line references are to that commit. The local checkout (`feat/landed-fly-to`) is 20 commits behind it, so the suites I ran locally ran on that branch.

**What I ran (verified).**

| Suite | Where | Result |
|---|---|---|
| `tests/infra_tests` (framework self-tests) | branch | 1014 passed, 30 s |
| `web` unit (`pnpm test`) | branch | 369 passed, 36 files |
| `web` component (`pnpm test:components`) | branch | 1031 passed, 51 files, 12 s |
| E2E and integration | not run locally | Evidence is from CI logs (below) |

**CI evidence read.** The last 100 workflow runs, the logs of every failed CI run in that window, and the summary line of the last 60 `E2E` runs. Also PRs #300, #306, #311 and issues #155, #298, #305, #310.

## Summary

| Layer | Score | Verdict | Top issue |
|---|---:|---|---|
| UI E2E | 7/10 | Strong framework, real proofs, too big and too slow-moving at the edges | 14 of the last 60 E2E runs needed a rerun. One retry turned a real HTTP 500 into a pass. |
| API E2E | 6/10 | Real and correct, but thin. The UI suite carries server proofs that belong here. | No mission, alert, session or visitor-isolation flow at the API layer |
| Integration | 7/10 | Excellent infrastructure cases, but one module is a hidden E2E suite | `services/api/tests/integration/test_missions.py` shares one simulator and ingestor across 12 drones. It caused 2 of the last 3 CI failures. |
| Component | 8/10 | Best layer: real browser, typed fakes, accessible queries | 19 of 52 component test files push state into Pinia directly, so they bypass the socket fake |

---

## 1. UI E2E (`tests/ui`, `tests/ui/infra`, `tests/infra`)

**Score: 7/10.** To raise it: fix the visitor token race, report server 5xx errors as failures instead of retrying them, and move six tests down a layer.

### Design and architecture

What is good:

- **Rules are enforced by code, not by review.** `tests/infra_tests/test_locator_boundaries.py`, `test_test_code_boundaries.py`, `test_layers.py` and `test_no_try_in_tests.py` enforce locators classes, panels without `Page`, no Playwright in `tests/infra`, and no `try` in tests. `test_e2e_skill.py` checks that every code block in the skill still parses and imports.
- **Almost every UI test asserts on the server too.** Examples: `test_alerts.py:29-30`, `test_commands.py:55-60`, `test_missions.py:72-79`, `test_session.py:63-67`. A page that only looks right cannot pass. This is the most valuable habit in the suite.
- **The fake drone** (`tests/infra/drones/fake.py`) is the right idea. It sends contract-valid messages through the real broker, so the ingestor, database, Redis, Socket.IO and page are all real. It handles at-least-once delivery (`fake.py:226-228`) and keeps timestamps strictly increasing (`fake.py:286-290`).
- **One waiting model:** `expect`, blocking listeners, and `Waiter` with backoff (`tests/infra/waiting.py`). All timeouts are in one frozen table (`tests/infra/timeouts.py`). No `sleep` is in any E2E test.
- **Isolation:** a fresh namespace for every test and every attempt, suite namespaces for class data, and reserves that hand out one drone per test (`tests/infra/drones/factory.py:213-229`).
- **Evidence handling** (scrubbed traces, an upload gate, a context that records nothing for visitors) is unusually careful.

What must change:

- **The suite is 2.5 times its own budget.** `choosing-tests` says "about 15 UI E2E journeys at most". `main` has 37 UI tests, and 16 of them are `real_sim` (all of `TestVisitorSimulation` and `TestVisitorIsolation` are marked at class level). The e2e-tests skill says the `real_sim` set "stays small". These are the tests that flake.
- **The docs have drifted.** `docs/architecture/e2e-plans/README.md` says 13 API and 32 UI tests. `main` has 14 and 37. CI reports 51 passed.

What could improve:

- **Cost.** The framework is 8,243 lines (`tests/infra`, `tests/ui/infra`) plus 9,694 lines of self-tests, for 1,498 lines of E2E tests. Each feature is justified, but the next contributor pays for all of it. Freeze new framework features until the suite shrinks.

### Does the layer do its job?

Mostly yes. It proves things only a browser on the real stack can show:

- an alert pushed to a colleague's open page without a reload (`test_alerts.py:32`)
- a marker drawn north of home, measured in pixels (`test_live_fleet.py`)
- a signed-out session refused by the server (`test_session.py:44`)
- a visitor's page never showing another visitor's drones (`test_visitor_isolation.py:69`)

Some tests re-prove what a lower layer already proves, or should:

| Test (main) | Why it belongs lower |
|---|---|
| `test_console_pages.py:92` `test_admin_reaches_..._from_the_top_navigation` | It asserts `aria-current` on nav links. That is the AppNav component plus the router. |
| `test_console_pages.py:153` `test_dispatcher_opening_the_logs_is_sent_to_the_map` | A client-side route guard per role. The skill says per-role visibility is not an E2E check. The server's 403 is what matters, and the service tests prove it. |
| `test_visitor_simulation.py:77` `..._welcomes_the_visitor_and_starts_nothing` | Lines 90-93 assert that the map and list are visible and that the connection badge has count 0: layout checks. Only line 89 (no sandbox on the server) is E2E material, and it is the flaky line. |
| `test_visitor_simulation.py:198-203` (inside the stop test) | "Simulation stopped." text, the Start again button and the map are visible: component checks added to a flow test. |
| `test_commands.py:169-171` (end of the landed Go to test) | The "Arrived" outcome text and the bell entry are notification component checks, appended to a 30-second real-sim flight. |
| `test_alerts.py:25`, `:77` | `"Geofence breach"` and `"Link lost"` are label wording. Arrival is proven by the row existing. Assert the row, not the words. |

### Are the tests real? Weak or tautological assertions

I found no test that mocks something and then asserts the mock. These are weak:

| Where | Problem |
|---|---|
| `test_console_pages.py:107-130` (both `..._newest_first` tests) | The expected order comes from the API's own list (`logged.commands`, or `events` reversed). If the API sorted wrongly, the page and the test would agree. The names promise "newest first", but nothing independent checks it. Build the expected order from the order of creation, or leave ordering to the component and unit tests. |
| `test_visitor_simulation.py:119` | `expect(done).not_to_be_empty()` passes for any text, including an error message. |
| `test_visitor_isolation.py:73`, `:108`, `test_visitor_simulation.py:147` | `drone_ids` contain their namespace, so these "not in" checks cannot fail while namespaces are distinct. They are preconditions dressed as assertions. The real isolation proofs (`expect_no_rows_of`, the 404 at line 83) are fine. |
| `test_visitor_simulation.py:123` | `visitor.api.drones.commands(courier_id)[0]` assumes the newest command is the test's SET_SPEED. A patrolling drone can receive patrol commands. This is a possible race; I did not see it fail. Look the command up by type instead. |
| `test_visitor_simulation.py:245` | It expects the transient state `FLYING`. A short flight can pass through FLYING between two polls. The COMPLETED wait after it is the real proof. |

### Reliability: what CI shows

In the last 60 `E2E` runs, **14 needed a rerun and 1 failed** (from the `pytest` summary lines). By test:

| Test | First-attempt failures | Cause (from logs) | Status |
|---|---:|---|---|
| `test_commands.py::..._no_answer_..._pops_up_...` | 9 | Shared toast overwritten by other workers | Fixed by #300 (stress run 50/50) |
| `test_visitor_simulation.py::..._welcomes_the_visitor_and_starts_nothing` | 3 (runs 49571605639, 49500708821, 49493670525) | `VisitorNotEnteredError` at line 89 | **No issue open** |
| `test_visitor_simulation.py::..._chat_flight_...` | 1 (run 49495716496) | Fixture: `POST /api/v1/sandbox -> 500 internal_error` | **No issue open: a product 500 hidden by a retry** |
| `test_visitor_simulation.py::..._five_drone_...` | 1 | not read | |
| `test_commands.py::test_one_go_to_...` | 1 failure (run 49313360584) | Fixed by the "wait for the fake drone to hover" commit | Fixed |

The two open patterns:

1. **A token-capture race in the framework.** `VisitorAccess` (`tests/ui/infra/visitor_access.py:41-81`) learns the visitor's token from a `context.on("response")` handler. The test sees the welcome card through `expect`, then calls `visitor.api`, and the handler may not have run yet. `bearer()` raises at once (`:58-63`) instead of waiting. Fix it in the framework: `bearer()` and `user` should block on a `Mailbox` or event with `Timeouts.event`, or `visit()` should wrap navigation in `page.expect_response(".../auth/visitor")`. The quarantine bot will propose this test next week (3 flaky runs in 7 days). Fixing the cause beats quarantining it.
2. **Retries hide server errors.** A 500 from `POST /sandbox` is a product bug, not a flaky test. The policy records the rerun as FLAKY, but nobody filed it. Treat a 5xx answer during a test as a hard failure that is not retried, or have the results ledger list every 5xx with its `correlation_id`.

Smaller points:

- The `history` fixture (`test_console_pages.py:54-74`) waits in teardown (`wait_for_command`, `missions.wait_for`). A slow teardown is charged to the next test's time budget and shows up as an error, not a failure. That is acceptable, but keep teardown waits rare.
- **What is right:** retries are recorded, quarantine changes need a person, flaky fixes link a 50-run stress run (#300, #306, #311), and the quarantine file is empty and validated.

---

## 2. API E2E (`tests/api`)

**Score: 6/10.** To raise it: add API flows for mission lifecycle, visitor isolation and session revocation, then delete the UI tests that only re-prove them.

### Design

- It is clean and uses the same facade, fake drones and listeners as the UI layer. `TestCommandOutcomes` (`tests/api/test_commands.py:49-109`) is a model suite: ACK, NACK, no reply and link loss, each proven on the pushed event **and** on the stored row, with the listener opened before acting.
- The class-scoped `sent` fixture (`test_commands.py:18-24`) is used correctly: tests read only fields that do not change while the class runs.
- `test_http_edge.py` checks the deployed edge (CSP, correlated 404, the proxy forwarding a viewer's token, the body limit). Only a deployed stack can prove these. Good.

### Does it do its job?

Only partly. The plans (`docs/architecture/e2e-plans/README.md`) list **0 API tests** for alerts, missions, sessions and visitors. Every server-side cross-service proof for those domains lives in the browser suite. That inverts the rule in `choosing-tests`: "first ask whether layers 3 plus 6 already prove it". Examples that fit here better:

- Mission ACTIVE, then ABORTED with RETURN_HOME, then the drone landed at home. Today this is `tests/ui/test_missions.py:108` with a browser attached.
- Visitor A gets 404 for visitor B's drone. Today this sits inside a two-browser UI test (`test_visitor_isolation.py:81-83`).
- The server refuses a signed-out refresh token. Today this is `test_session.py:63-65`. `skyhaul.sessions` already works without a browser.
- At the time of this review, `choosing-tests` named "API E2E for the 403" for a viewer's command, and only the chat 403 existed (`test_http_edge.py:48`). The test architecture plan (`docs/architecture/test-architecture.md`) moves endpoint rules such as this 403 to the API layer, and the skill now says so.

### Are the tests real?

Yes. No tautologies. One is weak:

- `tests/api/test_drones.py:25` `test_registered_drone_is_stored_in_the_database` registers through the API and reads the row back. API-to-Postgres is an integration fact (`services/api/tests/integration/test_auth_and_registry.py`). It adds little at E2E cost.

### Reliability

No API test needed a rerun in the 60 runs I read. `TestCopilot` is `real_sim` and uses a visitor sandbox, so it can hit the same `POST /sandbox` 500 as the UI chat test.

---

## 3. Integration (`services/*/tests/integration`, `contracts/tests/integration`)

**Score: 7/10.** To raise it: split `test_missions.py` so no test shares a running simulator, fix the simulator log reader, and replace the two sleep-based "nothing changed" proofs with fences.

### Design

What is good. These tests prove what only real infrastructure can:

- `services/ingestor/tests/integration/test_ingestor.py:228` sends an undecodable message to the dead-letter exchange while good messages keep flowing. `:258` crashes between commit and ack and checks that redelivery adds no duplicate row. `:321` checks that a Postgres outage acks nothing and that recovery writes everything once.
- `services/api/tests/integration/test_realtime.py` uses real python-socketio clients. It proves **absence** with a fence event instead of a sleep (its docstring, lines 7-10). That is the best technique in the repository. Spread it.
- Migrations, database roles and constraints (`services/fleet_core/tests/integration/`), plus the Redis ACL (`services/copilot/tests/integration/test_redis_acl.py`).
- `services/api/tests/integration/test_alert_removal_storage.py` uses EXPLAIN to prove that an index can be used. It is short and real.

What must change:

- **`services/api/tests/integration/test_missions.py` is an E2E suite in disguise.** The module-scoped `sim` fixture (`:75-126`) runs the simulator as a subprocess and the ingestor as a thread, for 12 role-named drones (`FLYER` … `AIRBORNE`, `:59-70`). Tests share that live system, so one test's traffic reaches another's assertions. CI shows this:
  - #305 / PR #306: a test ran before LIVER's first heartbeat (run 49571605646).
  - PR #311: the drain caught another drone's alert push (run 49580075365).

  Each fix narrowed one test. The cause, a shared running simulator, remains. Give each test its own namespace-scoped simulator (the E2E layer already does this), or move the flying tests to API E2E, which is where flights belong.
- **The simulator log reader races the writer.** `SimProcess.logs()` (`services/drone_sim/tests/integration/conftest.py:120-122`) runs `json.loads` on every line that starts with `{`, including a half-written last line. stdout and stderr also go to the same file (`:168`). Today's `main` CI failed exactly this way (run 49759849862: `test_signal_with_messages_in_flight_..._drained[SIGTERM]`, `JSONDecodeError: Unterminated string`). Skip the last line unless it ends in a newline, and give stderr its own file. **No issue is open.**

### Are the tests real? Weak or mislabelled

| Where | Problem |
|---|---|
| `services/api/tests/integration/test_commands.py:336` | `time.sleep(1.0)`, then it asserts that a late NACK did not change the command. If the ingestor is slower than 1 s, the test passes without proving anything: a false pass, not a flake. Publish a fence message and wait for it. |
| `services/api/tests/integration/test_missions.py:496` | Same pattern: `time.sleep(1.0)  # both copies have been flushed`, before asserting that a redelivered alert is stored once. |
| `services/api/tests/integration/test_missions.py:506` (same test) | It also asserts that a viewer gets 403 when acknowledging. That is a permission rule. The `choosing-tests` "smells" list names business rules in integration tests. |
| `services/api/tests/integration/test_conditional_launch.py:48-69` | Marked `integration`, but it stubs both Redis (`service.live_states`) and the broker (`publisher.submit`). Only Postgres is real. These are useful service tests with a database. Name them so, and do not count them as broker proof. |
| `services/api/tests/integration/test_infra.py:44` | `test_env_example_keeps_the_new_secrets_empty` uses no container. The compose tests (`:52-98`) assert the literal rendered config. They are useful policy checks, but they are lint, not integration. |

### Reliability

- In the window I read, all 3 failed CI runs were integration flakes: 2 from the shared `sim` and 1 from the log reader. The E2E main job had no first-attempt failures in the same days.
- **Issue #310 duplicates #155.** Both are open and cover the same 200-drone heartbeat cadence test. It measures arrival times at the consumer (`services/drone_sim/tests/integration/test_drone_behavior.py`), so broker and runner jitter count against the simulator. Close one. My recommendation: judge cadence from the envelope `ts`, and keep arrival times only for the count over 10 s.
- Integration tests are not retried in CI. That is correct, and it is why these flakes are visible here and hidden at E2E.

---

## 4. Component (`web/src/**/*.test.ts`, `web/tests`)

**Score: 8/10.** To raise it: send pushes through `fake-socket.ts` instead of the stores, and remove the CSS-class queries.

### Design

What is good:

- It runs in a real Chromium (Vitest browser mode) at a fixed viewport.
- MSW fake endpoints are typed from the generated OpenAPI types, and each domain has its own fake db with `reset()`. Every domain's happy path is registered in setup, so a request with no handler fails.
- Faketories hold the data. No test mocks `fetch` or the API client. I checked every `vi.mock`: in component tests it only swaps the socket module for `tests/fake-socket`.
- Queries are by role and label. `getByTestId` is rare: at most 11 per file, mostly for data attributes and the map.
- Assertions are on user-visible results and on the requests the component sent, for example `CommandForm.test.ts`: `fakeDb.commands.flyToRequests` must equal exactly one request with the typed body.
- Shared parts have axe checks in both themes.
- Leaflet spies (`FleetMap.test.ts`, 16 of them) pass through to the real library. The skill allows them for the map.

What must change:

- **Pushes skip the socket.** 19 of 52 component test files call a store's `apply*` methods directly (`applyUpdate`, `applyState`, `applyEvent`; for example `FleetMap.test.ts` 22 times, `MissionDetail.test.ts` 10, `TryThis.test.ts` 12). More files touch a store for setup (`loadAll`, `select`, `set`), which is fine. The skill says "the socket is faked with `fake-socket.ts`, which tests drive by calling the registered handlers", and "reaching into [the store] is not [fine]". Through the store, a renamed socket event or a broken event-to-store mapping still passes every component test. Add one `fakeSocket.push("drone.state", …)` helper and use it everywhere.

### Are the tests real? Weak points

| Where | Problem |
|---|---|
| `web/src/components/BatteryBar.test.ts:56`, `:64`, `:82`, `:84` | `querySelector(".bar")` and `".text"`: CSS-class queries, which the skill forbids. Expose the dimmed state as a data attribute or an accessible description. |
| `AppButton.test.ts:103`, `views/AlertsView.test.ts:728`, `views/DronesView.test.ts:333` | The same kind of CSS-class query. The Leaflet class queries in `FleetMap.test.ts` (`:175`, `:410`) are acceptable as third-party internals. |
| `web/src/stores/missions.test.ts:481` (unit, jsdom) | It waits a real 60 ms to prove that no start request is sent. A slow start passes. Fake timers or a request fence would make it exact. `:443` adds a real 20 ms delay in a handler. |

No tautologies were found in the files I sampled: `CommandForm`, `BatteryBar`, `FleetMap`, `FleetView`, `TryThis` and the store tests.

### Reliability

1031 tests in 12 s locally, all passing. No flaky history in CI for web tests in the window I read.

---

## The 10 most valuable changes

| # | Change | Layer | Effort |
|---:|---|---|---|
| 1 | Fix the `VisitorAccess` token race: `bearer()` and `user` wait on an event with a timeout, or `visit()` waits for the `/auth/visitor` response. This removes the only open E2E flake pattern. | UI E2E framework | S |
| 2 | File the `POST /api/v1/sandbox` 500 (run 49495716496, correlation id in the log). Make any 5xx during an E2E test a non-retried failure, or at least list it in the results ledger. | UI E2E policy | S |
| 3 | Fix `SimProcess.logs()`: skip an unterminated last line and give stderr its own file. Today's `main` is red because of it. | Integration | S |
| 4 | Remove the shared running simulator from `services/api/tests/integration/test_missions.py`: one namespace-scoped simulator per test, or move the flying cases to API E2E. | Integration | M |
| 5 | Move server-side proofs down to API E2E: mission abort to home, visitor 404 isolation, signed-out refresh refused. Then cut the UI versions to the page-only part. (A viewer's 403 on a command is an endpoint rule: it belongs to the API layer, see `docs/architecture/test-architecture.md`.) | API and UI E2E | M |
| 6 | Bring the UI suite back toward the 15-journey budget. Delete or move the six component-level checks in the UI table above. Reduce `real_sim` to the set the skill names. | UI E2E | M |
| 7 | Replace the sleep-based "nothing changed" checks (`test_commands.py:336`, `test_missions.py:496`, `web/src/stores/missions.test.ts:481`) with fences, as `test_realtime.py` does. | Integration, unit | S |
| 8 | Add a `fakeSocket.push` helper and route component-test pushes through it instead of `store.apply*`. | Component | M |
| 9 | Make the "newest first" Logs tests independent of the API's own order, or drop the ordering claim from their names (`test_console_pages.py:107`, `:119`). | UI E2E | S |
| 10 | Housekeeping: close one of #155 and #310, update the counts in `e2e-plans/README.md` (14 API, 37 UI), rename the stubbed integration tests (`test_conditional_launch.py`, the compose lint in `test_infra.py`). | Docs, integration | S |
