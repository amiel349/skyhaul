# M4 end-to-end test framework

Playwright (Python) and pytest, with pytest-xdist for parallel runs and Allure for the report. Decisions: [ADR 0021](../adr/0021-e2e-framework.md). It replaces the earlier M4 design and the unmerged `test/m4-framework` branch. Isolation rules come from [ADR 0004](../adr/0004-test-isolation.md).

## 1. Test shape

One facade object per test, setup through fixtures, page objects that expose locators, Playwright's `expect` for assertions. Four rules keep it safe in parallel:

- No global clearing (`db.clear_alerts()`). Each test owns its drones and checks only those.
- No global counts ("total is 0"). Filter to your own drone first, then count.
- There is no "create alert" endpoint. Alerts come from drones, so a fake drone raises them through the real pipeline.
- Fixtures are nouns (`skyhaul`, not `get_skyhaul`). Actions live on the component (`alerts.remove_filtered()`). Classes may group tests, but a base class carries no logic.

```python
class TestAlerts:
    @pytest.fixture(autouse=True)
    def drone(self, skyhaul):
        # own namespace, registered through the API, cleaned up after
        drone = skyhaul.drones.fake(battery=18)
        drone.raise_alert("LOW_BATTERY")
        drone.raise_alert("LINK_LOST")
        return drone

    def test_remove_filtered_alerts(self, skyhaul, drone):
        alerts = skyhaul.ui.fleet.open().alerts
        alerts.filter(drone=drone.name)
        expect(alerts.total).to_have_text("2")
        alerts.remove_filtered()
        expect(alerts.total).to_have_text("0")
        assert skyhaul.api.alerts.list(drone=drone.id) == []
```

The last line checks the server through the API, so a UI that only hides rows cannot pass.

## 2. Layers

Each layer only knows the one below it. Every class receives what it needs in its constructor and fixtures do the wiring. Only `Settings` reads the environment, so any piece can be replaced by a fake in the test infrastructure's own unit tests.

| Layer | Contents |
|---|---|
| Tests | `tests/ui/test_alerts.py`, `tests/api/test_commands.py`, ... |
| Facade | `Skyhaul` with `.ui`, `.api`, `.drones`, `.sim`, `.events`, `.db` |
| Services | UI pages, `SkyhaulApi` (domain clients), `DroneFactory` and `FakeDrone`, `SimulatorControl`, `PostgresDb` and `RedisDb` |
| Parts | Components, `HttpTransport` (httpx, auth, logging), `BrokerChannel` (pika and the Codec), `EventListener` (Socket.IO waits) |
| Config | `Settings` from the environment once per session, injected by fixtures, never imported |

**Three UI levels.** A *page* is a route you can open (`FleetPage`, `LoginPage`, `DemoLimitPage`). A *panel* is a region of a page with its own root locator (fleet list, map, alerts, drone panel, command form, command log, missions, simulation bar). A *widget* is a small reusable control (the `AppSelect` dropdown, the `ConfirmDialog` modal, a status chip). Pages are made of panels and panels use widgets, so one class serves every place that shows it.

Page objects expose actions as methods and locators as properties. They never assert; tests assert with `expect`, which waits. Locators use roles and labels first and `data-testid` where text is not stable. API domain clients take a transport in their constructor, the same shape as the in-process Flask helpers (`api_support`), so both suites read alike.

```python
class AlertsPanel:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def total(self) -> Locator:
        return self._root.get_by_test_id("alert-badge-count")

    def filter(self, *, drone: str) -> None:
        self._root.get_by_label("Drone").select_option(label=drone)

    def remove_filtered(self) -> None:
        self._root.get_by_role("button", name=re.compile(r"^Remove \d+ filtered")).click()
        self._root.page.get_by_role("dialog").get_by_role("button", name="Remove").click()
```

## 3. Browser, context and page

The API limits sign-ins to 5 a minute per user and 20 a minute per address, and session refreshes to 30 a minute per address. All workers on a CI runner share one address. A refresh token is single use, so sharing one saved session between contexts makes the server revoke it as a replay.

| Object | Lives for | Why |
|---|---|---|
| Browser | one per worker | Starting Chromium is the slowest step (pytest-playwright's default). |
| BrowserContext | one per worker per role (admin, dispatcher, viewer) | Signs in once through the context's own request client, so its cookie jar holds a live session. Logins per run stay at workers times roles. |
| Page | one per test | A clean tab. An init script resets storage at the start of each test, so a toggle left on by one test cannot leak into the next. |
| Fresh BrowserContext | one per test, session tests only | Login, logout, reload and visitor tests change the session itself. They get their own user and context, and a marker groups them on one worker. |

**Refresh limit.** Each page load calls refresh once, so four workers loading pages faster than every eight seconds would hit 30 a minute. The three auth limits are therefore settings (`LOGIN_LIMIT_PER_IP_EMAIL`, `LOGIN_LIMIT_PER_IP`, `SESSION_LIMIT_PER_IP`) with today's values as defaults, raised only by `deploy/compose.e2e.yaml`. The limits themselves stay proven by the API integration tests.

## 4. Fixtures

Fixtures build the object graph and tests never construct infrastructure classes. Scope follows cost: expensive things live long, anything a test can change lives for one test.

| Fixture | Scope | Gives |
|---|---|---|
| `settings` | session | URLs, credentials and timeouts from the environment; fails fast if the stack is not healthy. |
| `staff_users` | session (per worker) | One admin, dispatcher and viewer per worker, created through the admin API with generated passwords. |
| `api` | session (per worker) | `SkyhaulApi` signed in as that worker's admin, for setup and server-side checks. |
| `role_context` | session (per worker), per role | Signed-in `BrowserContext` with video and tracing configured. |
| `namespace` | function | A fresh namespace such as `e2ew1n007`; reset and drones removed at teardown even if the test failed. |
| `page` | function | New tab in the role's context, storage reset, trace chunk started. |
| `skyhaul` | function | The facade, bound to this test's page and namespace. |

```python
# tests/conftest.py (shape only)
@pytest.fixture
def skyhaul(page, api, namespace, broker, sim, settings) -> Skyhaul:
    return Skyhaul(
        ui=Ui(page, settings.web_url),
        api=api,
        drones=DroneFactory(api, broker, namespace),
        sim=sim.scoped(namespace),
        events=EventListenerFactory(settings, api.token),
    )


# the role is chosen with a marker; dispatcher by default
@pytest.mark.role("viewer")
def test_viewer_sees_no_remove_button(skyhaul, drone): ...
```

## 5. Test data

The most reliable way to put the system in a state is to use the entrances production uses, minus the physics. In order of preference:

| Tool | What it does | Used for |
|---|---|---|
| API setup | Registers drones, sends commands, creates missions, acknowledges and removes alerts over HTTP. | Every precondition that has an endpoint. Never drive the UI to set up a test. |
| `FakeDrone` | Publishes contract-valid telemetry through `skyhaul_contracts.Codec` and answers commands with an ACK or NACK you choose. Sets position, battery and flight state at once and raises any alert. | Most UI tests: alerts, battery, command results, positions, trails. Exact and instant. |
| Real simulator | Spawned drones with real flight, battery drain and injected faults through its control API. | A small `@pytest.mark.real_sim` set: the live map smoke test, missions, visitor sandboxes, one journey per fault. |

Everything still flows through the real ingestor, database, Redis and Socket.IO, so a `FakeDrone` test is still end to end. Only the drone is replaced, and it is a separate system behind the message contract anyway. Database writes are not a way to set tests up: they would skip the code under test and fight parallel workers.

### Database access: `infra/db`

`PostgresDb` (`postgres_db.py`) and `RedisDb` (`redis_db.py`) are injected like every other client and reached as `skyhaul.db.postgres` and `skyhaul.db.redis`. They expose named queries (for example "the audit entry for this alert" or "the live state of this drone"), never raw SQL in a test.

- **Read to verify** what the API does not show: audit rows, soft deletes, telemetry rows, Redis live state and keys left behind after a sandbox stops.
- **Write only** where nothing else can create the state (for example ageing a row to test expiry), only on rows of the test's own namespace, and with a comment saying why.
- **Never clear tables or flush Redis**: other workers are using them.
- Connection settings come from `Settings` (`E2E_DATABASE_URL`, `E2E_REDIS_URL`) with no defaults; passwords are never logged.

```python
drone = skyhaul.drones.fake(name="Courier 1", battery=55, at=TEL_AVIV.center)
drone.on_command("GOTO", reply=Nack("MISSION_ACTIVE"))  # script the answer
drone.fly_to(lat=32.08, lon=34.79)  # one POSITION message, no physics
drone.raise_alert("LOW_BATTERY")
```

## 6. Parallel runs

Python has no Playwright runner of its own, so parallelism comes from two layers.

| Layer | How | Isolation |
|---|---|---|
| Workers on one machine | `pytest -n 4 --dist loadgroup` | Shared stack. Each test owns a fresh namespace and asserts only on its own drones and alerts. |
| CI shards | A matrix of jobs, each with its own stack; tests split by recorded duration (pytest-split) | Separate machines and stacks, nothing shared. |
| Serial group | `@pytest.mark.xdist_group("session")` | Visitor sandboxes and session tests run on one worker, because their limits are per address. |

Start with one CI job at four workers. Add shards when the job passes about eight minutes. A test that fails then passes on a rerun (pytest-rerunfailures) is reported as flaky in the report and the job summary, never hidden as green.

## 7. Evidence

| Evidence | When | How |
|---|---|---|
| Playwright trace | kept on failure | Tracing starts on the role context; each test is one chunk (`start_chunk` / `stop_chunk`), so a shared context still gives one trace file per test. |
| Video | kept on failure | Recorded per page, deleted after a pass. |
| Screenshot | on failure | Full page, attached to the report. |
| Framework log | always, attached on failure | Every API call, broker message and awaited event with the correlation id, method, path, status and duration. Never headers, cookies, tokens or passwords. |
| Browser log | attached on failure | Console errors and failed requests from the page. |
| Service logs | attached on failure | API and ingestor lines filtered by the test's correlation ids. |

Allure shows steps, attachments and history in one page. CI credentials are generated for each run and the stack is thrown away afterwards, so a trace never leaks a usable secret. Artifacts are uploaded only on failure and kept for a few days.

## 8. Folder layout

```
tests/
  conftest.py               # settings, browser, contexts, page, skyhaul, evidence hooks
  infra/
    settings.py             # Settings dataclass from env
    skyhaul.py              # the facade
    api/                    # HttpTransport + domain clients (alerts, drones, commands, missions, users, sandbox)
    db/                     # PostgresDb, RedisDb (named queries, injected)
    drones/                 # FakeDrone, DroneFactory, BrokerChannel
    sim/                    # SimulatorControl
    events/                 # Socket.IO EventListener with timed waits
    ui/
      pages/                # FleetPage, LoginPage, DemoLimitPage
      components/           # AlertsPanel, MapView, DronePanel, CommandForm, SimulationBar, MissionsPanel
    evidence/               # trace, video, logs, Allure attachments
  api/                      # API end-to-end tests (no browser)
  ui/                       # browser tests
  infra_tests/              # unit tests of the test infrastructure itself (fakes, no stack)
```

`make e2e-up` starts the stack with `deploy/compose.e2e.yaml` and the simulator. `make e2e` checks the API answers, then runs `uv run --group e2e pytest tests -n 4`. The suite stays out of `make test` (the pytest `testpaths` do not include `tests/`), and its dependencies live in the separate `e2e` uv group.

## 9. Build plan

Small pull requests, each green on its own.

| PR | Contents | Proof |
|---|---|---|
| 1 | This note, ADR 0021, configurable auth limits, E2E compose override, `make e2e`, `e2e` dependency group, empty `tests/` skeleton | API integration tests still prove today's limits; a unit test proves a configured value is used |
| 2 | Settings, `HttpTransport`, API clients, fixtures, evidence hooks, framework unit tests | API smoke: register a drone, send a command |
| 3 | `FakeDrone` and `EventListener` | Command ACK, NACK and timeout seen on the socket |
| 4 | Browser lifecycle, pages, components | UI: alerts raise, filter, acknowledge, remove; a viewer sees no actions |
| 5 | Real-simulator set | Live map movement, a mission, a visitor sandbox |
| 6 | CI workflow, Allure report, flaky reporting | A deliberately failing test leaves a trace, video and logs |
| 7 | Deferred items from issue #19 that belong at this layer | One test per item |

Issues #100 to #103 from the earlier plan are replaced by these.
