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
| Facade | `Skyhaul`: actors (`.admin`, `.dispatcher`, `.viewer`, `.new_actor(role)`), `.api`, `.drones`, `.sim`, `.db`, `.waiter`; later `.ui` and `.events` |
| Services | UI pages, `Actors`, `SkyhaulApi` (domain clients), `DroneFactory` and `FakeDrone`, `SimulatorControl`, `PostgresDb` and `RedisDb` |
| Parts | Components, `HttpTransport` (httpx, auth, logging), `BrokerChannel` (pika and the Codec), `EventListener` (Socket.IO waits) |
| Config | `Settings` (with a frozen `Timeouts`) from the environment once per session, injected by fixtures, never imported |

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

## 4. Fixtures and actors

Fixtures build the object graph. Tests never construct infrastructure classes, and never handle settings, URLs, namespaces or timeouts: those are injected into the classes that use them. `tests/infra_tests/test_test_code_boundaries.py` reads the source of `tests/api` and `tests/ui` and fails if a file asks for a wiring fixture or builds a framework class.

Tests and their suites use only these:

| Fixture | Scope | Gives |
|---|---|---|
| `skyhaul` | function | The facade: actors, drones in this test's namespace, simulator, databases, waiter. |
| `skyhaul_api` | session (per worker) | The worker admin's `SkyhaulApi`, for class and module setup and server-side checks. |
| `skyhaul_db` | session (per worker) | `postgres` and `redis` named queries (`skyhaul.db` is the same object). |
| `suite_drones` | class | A `DroneFactory` bound to the class's own namespace (`suite_namespace`). |

The rest is wiring: `settings` (fails fast and names every missing variable), `api_sessions` (fails fast if the stack is not ready), `waiter`, `actor_factory`, `shared_actors`, `actors`, `simulator`, `namespaces`, `namespace` and `drone_factory_for`. The browser adds `role_context` (a signed-in `BrowserContext` per role per worker, with tracing) and `page` (a new tab per test) in PR 4.

### Actors

An `Actor` is one signed-in user: `Actor(user, api)`, and `ui` joins it in PR 4. Actors are composed, not inherited: `Skyhaul` receives an `Actors` provider in its constructor.

| In a test | Actor | Lives for |
|---|---|---|
| `skyhaul.admin` | The worker's admin. Every test starts here: `skyhaul.api` is `skyhaul.admin.api`. | The worker |
| `skyhaul.dispatcher`, `skyhaul.viewer` | The worker's actor of that role | The worker |
| `skyhaul.new_actor(role)` | A new user with its own session, for logout and session tests | The test |

- A shared actor is created through the admin API with a generated password and signed in **the first time a test uses it**, then reused. A run costs one sign-in per role a worker uses, plus one per worker for the bootstrap admin. Shared actors are deactivated at the end of the worker's session. A test must never sign one out or change its user.
- **Switching actors signs nobody out.** Each actor has its own token and transport, and the transport keeps no cookies, so a sign-in never presents another session's refresh cookie (which the API would revoke).
- A **new actor** is a new user, so nothing done to it can reach a shared one. It is deactivated at test teardown; a failure there is a teardown error beside the test's result.
- **Long runs.** Access tokens live 15 minutes. The transport asks for the token on every request, and it signs in again 60 s before expiry (it does not use the single-use refresh cookie).
- **Visitors are not here yet.** A separate pull request makes the visitor limits configurable first. A visitor will then be new for every test and never shared; `Actors` is where it joins. Nothing stands in for it until then.

### Drones

`skyhaul.drones` is a `DroneFactory` bound to the test's namespace. `register()` adds a drone that nobody simulates. `launch()` spawns one in the simulator, registers it and returns it once it is live (the API shows it landed). It waits up to the slow-operation timeout, which a test may override with `launch(timeout=...)`. `FakeDrone` joins the same factory in PR 3.

### Suite setup and teardown

Data that is expensive to make can be shared by the tests of one class. It needs an owner, because other workers and other classes run beside it:

```python
class TestRegisteredDrone:
    @pytest.fixture(scope="class")
    @classmethod
    def courier(cls, suite_drones: DroneFactory) -> Drone:
        return suite_drones.register(name="Suite courier")  # removed with the class

    def test_registered_drone_is_served_to_a_viewer(self, skyhaul, courier): ...
    def test_registered_drone_is_stored_in_the_database(self, skyhaul_db, courier): ...
```

Setup that creates something outside the namespace uses `skyhaul_api` and `yield`, and removes it after the `yield`:

```python
@pytest.fixture(scope="class")
@classmethod
def operator(cls, skyhaul_api: SkyhaulApi) -> Iterator[Thing]:
    thing = skyhaul_api.things.create(...)
    yield thing  # teardown runs even when tests of the class failed
    skyhaul_api.things.remove(thing.id)
```

(`things` stands for any domain client.)

- `suite_namespace` has the guarantees of the per-test namespace: unique across workers and runs, never `sb`, reset before setup, and reset with its drones removed at class teardown, even when a test or the setup itself failed. Cleanup errors are reported as a teardown error next to the tests' own results.
- **Suite data is read-only for tests.** A test that changes it makes its siblings depend on the order they run in. Such a test makes its own drone with `skyhaul.drones`.
- **One worker per suite.** A class that uses `suite_namespace` is put in an `xdist_group` of its own, so `--dist loadgroup` sets it up once. A group named on the test wins. Without `loadgroup`, each worker sets up its own copy: slower, still isolated.
- **Reruns.** A rerun gets a new per-test namespace but keeps the class's data, because the class is not set up again.

## 5. Test data

The most reliable way to put the system in a state is to use the entrances production uses, minus the physics. In order of preference:

| Tool | What it does | Used for |
|---|---|---|
| API setup | Registers drones, sends commands, creates missions, acknowledges and removes alerts over HTTP. | Every precondition that has an endpoint. Never drive the UI to set up a test. |
| `FakeDrone` | Publishes contract-valid telemetry through `skyhaul_contracts.Codec` and answers commands with an ACK or NACK you choose. Sets position, battery and flight state at once and raises any alert. | Most UI tests: alerts, battery, command results, positions, trails. Exact and instant. |
| Real simulator | Spawned drones with real flight, battery drain and injected faults through its control API. | A small `@pytest.mark.real_sim` set: the live map smoke test, missions, visitor sandboxes, one journey per fault. |

Everything still flows through the real ingestor, database, Redis and Socket.IO, so a `FakeDrone` test is still end to end. Only the drone is replaced, and it is a separate system behind the message contract anyway. Database writes are not a way to set tests up: they would skip the code under test and fight parallel workers.

### Database access: `infra/db`

`PostgresDb` (`postgres_db.py`, a session opened read-only, as the API's database role, which has no DELETE or TRUNCATE) and `RedisDb` (`redis_db.py`) are injected like every other client and reached as `skyhaul.db.postgres` and `skyhaul.db.redis`. They expose named queries (for example "the audit entry for this alert" or "the live state of this drone"), never raw SQL in a test.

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

**pytest is capped below 9.2.** pytest 9.2 renamed the attribute that pytest-xdist 3.8 sets for a group, so `--dist loadgroup` silently ignored every `xdist_group` and spread the group over all workers. Lift the cap when an xdist release supports 9.2; `tests/infra_tests/test_suite_fixtures.py` fails if grouping stops working. Group suffixes (`@group`) are left out of the results file, so its ids match `quarantine.yaml`.

Start with one CI job at four workers. Add shards when the job passes about eight minutes.

### One stack per run

The E2E stack is its own Compose project, `skyhaul-e2e`: its own containers, volumes, networks, API image and host ports (API 28000, Postgres 25432, RabbitMQ 25672, Redis 26379, simulator 28100, all on 127.0.0.1). It runs beside the dev stack and never sees dev data. `tools/e2e_stack.py` owns it:

- The project name is a constant passed with `-p`. No make variable or shell variable can change it, so the destructive commands cannot be aimed at the dev project.
- Compose runs with a clean environment, because a shell that exports the dev `.env` would otherwise override the E2E env file.
- Before starting, the resolved config must publish only E2E ports on 127.0.0.1 and own all its volumes, networks and named images.
- Secrets are generated by `scripts/gen-env.sh` into the git-ignored `.env.e2e` and never printed. The first admin is created from it by a one-shot `e2e-admin` service.

A run owns its stack for its whole duration: one run at a time per stack, and in CI a new stack for every job. Locally the stack is kept between runs, so tests must pass against a used database (fresh namespaces and users). `make e2e FRESH=1` first deletes the E2E volumes and secrets (and only those), then starts a new stack. `make e2e-down` keeps the database; `make e2e-down FRESH=1` does not.

**Tests that need an empty system.** Namespaces cannot give a test an empty fleet or a global count. Such a test is marked `skyhaul_empty_system`, is left out of the parallel run and runs alone in its own CI job on a new stack. The marker is registered and its job added with the first test that needs it; until then, strict markers refuse it.

### Retries and quarantine

| Rule | How |
|---|---|
| Up to 3 attempts per E2E test in CI | 2 reruns through pytest-rerunfailures. Off by default locally; `E2E_RETRIES=1` (or `--skyhaul-retries`) turns it on. Never applied to `tests/infra_tests`. Each attempt gets a new per-test namespace; a class's suite data is kept. |
| A fail-then-pass is flaky, never passed | Listed in the terminal summary and, with `--skyhaul-results`, in a JSON file (`make e2e` writes `e2e-results/main.json`): every test's outcome (`passed`, `failed`, `skipped`, `flaky`), attempts, quarantine state and redacted first error. Only the xdist controller writes it, atomically. The later weekly bot reads it. |
| Quarantine | `tests/quarantine.yaml`: test id, state (`flaky` or `skip`), date, reason, links. A `skip` needs a GitHub issue link. A bad entry, a duplicate or an id that names no test stops the run with a message. |
| Markers | `skyhaul_flaky(reason)` and `skyhaul_skip(reason, issue)`, registered with strict markers. The file applies them; they may also be written on a test. `skyhaul_skip` without a reason and issue link fails collection. |
| What runs | `make e2e` skips both states, so each stays visible with its reason. `make e2e-flaky` runs only the flaky ones; an empty set passes. |
| Leaving quarantine | Only a person removes an entry, in a reviewed pull request. No code writes the file, removes an entry or downgrades one. |

A `[case]` id is checked against the collected cases, except when the command line names single tests (`file.py::test`), because then not every case is collected. The file and function of every id are always checked, from the source.

## Waiting and timeouts

No test sleeps. There are three kinds of waiting:

| Waiting for | Use | How it waits |
|---|---|---|
| UI state | Playwright's `expect`, used directly (never wrapped) | Playwright retries the assertion. |
| A pushed event (Socket.IO) | The event listener (a later pull request) | Blocks until the listener is notified. It does not poll. |
| State nothing pushes: REST, Postgres, Redis, the simulator | `Waiter.wait_until`, injected and reached as `skyhaul.waiter` | Polls. The only place in the framework that pauses between checks. |

```python
answered = skyhaul.waiter.wait_until(
    lambda: skyhaul.api.commands.get(sent.id),
    lambda command: command.status in FINAL_COMMAND_STATUSES,
    description=f"the drone's reply to ARM {sent.id}",
)
```

`wait_until(probe, condition, *, description, timeout=None, ignore=())` uses a monotonic deadline and an interval that starts at 0.1 s and doubles up to 1 s, with an interruptible pause. Only the exceptions listed in `ignore` mean "not yet"; any other is raised at once. The failure message has the description, the elapsed time and the redacted last value or last ignored error. The clock and pause are injected, so its unit tests run instantly. A class that owns data gets the same `Waiter` injected when it needs a named wait; such a method is added only when tests would repeat it or the condition is not obvious.

Every timeout is a field of the frozen `Timeouts` (`infra/timeouts.py`), part of `Settings`. No other module holds a timeout number.

| Field | Default | For |
|---|---|---|
| `ui_expect` | 10 s | Playwright `expect` |
| `http` | 10 s | One network call: HTTP, a database or Redis query |
| `event` | 10 s | A pushed event |
| `poll` | 10 s | `Waiter` |
| `slow_operation` | 30 s | A wait known to be slow, such as a new drone's first telemetry |
| `test` | 90 s | One E2E test with its fixtures. Applied to E2E tests only; the other suites keep their 30 s default. A test's own `timeout` marker wins. |

`E2E_TIMEOUT_MULTIPLIER` (default 1.0, must be positive) scales all of them for a slow machine.

## 7. Evidence

| Evidence | When | How |
|---|---|---|
| Playwright trace | kept on failure | Tracing starts on the role context; each test is one chunk (`start_chunk` / `stop_chunk`), so a shared context still gives one trace file per test. |
| Video | kept on failure | Recorded per page, deleted after a pass. |
| Screenshot | on failure | Full page, attached to the report. |
| Framework log | always, attached on failure | Every API call, broker message and awaited event with the correlation id, method, path, status and duration. Never headers, cookies, tokens or passwords. |
| Browser log | attached on failure | Console errors and failed requests from the page. |
| Service logs | attached on failure | API and ingestor lines filtered by the test's correlation ids. |

The table above is the finished design. Today the framework log exists; trace, video, screenshot and browser log arrive with the browser (PR 4), and service logs with CI (PR 6).

**Redaction** happens before anything is written:

- Passwords and tokens travel as `Secret`, so a traceback that prints a function's arguments shows `Secret(****)`. Errors from httpx and psycopg are re-raised without their frames.
- Every pytest report (traceback, captured output) is redacted before the terminal, JUnit XML or Allure read it.
- Allure builds failure messages from the raw exception, so its file writer is replaced with a redacting one. The run stops if there is no writer to replace.
- The redactor removes registered values and anything shaped like a credential.
- A binary attachment is withheld until its type has a scrubber. PR 4 must add scrubbers for traces (which hold headers and cookies), and decide on screenshots and video, before attaching them.

Allure shows steps, attachments and history in one page. CI credentials are generated for each run and the stack is thrown away afterwards, so a trace never leaks a usable secret. Artifacts are uploaded only on failure and kept for a few days.

## 8. Folder layout

`(later)` marks what a later pull request adds.

```
tests/
  conftest.py               # fixtures: the composition root (browser, contexts and page later)
  quarantine.yaml           # flaky and skipped tests; edited by people only
  infra/
    settings.py             # Settings dataclass from env
    timeouts.py             # every timeout, and the multiplier
    waiting.py              # Waiter
    skyhaul.py              # the facade
    actors.py               # ActorFactory, SharedActors, the actors of one test
    namespace.py            # namespaces per test and per class, cleanup
    plugins.py              # wires the pytest plugins
    api/                    # HttpTransport, ApiSessions, domain clients (alerts later)
    db/                     # PostgresDb, RedisDb (named queries, injected)
    sim/                    # SimulatorControl
    evidence/               # redaction, framework log, Allure writer (trace and video later)
    policy/                 # quarantine, selection and retries, flaky results
    utils/                  # one module per topic, only what is used (json_files)
    drones/                 # DroneFactory (later: FakeDrone, BrokerChannel)
    events/                 # (later) Socket.IO EventListener with timed waits
    flows/                  # (later) multi-step UI journeys built from page objects
    ui/                     # (later) pages and components
  api/                      # API end-to-end tests (no browser)
  ui/                       # (later) browser tests
  infra_tests/              # unit tests of the test infrastructure itself (fakes, no stack)
tools/e2e_stack.py          # the isolated E2E stack
```

`make e2e-up` starts the isolated stack with the simulator. `make e2e` checks that it is ready, passes its settings to pytest and runs `tests/api` and `tests/ui` on 4 workers. The suite stays out of `make test` (the pytest `testpaths` do not include `tests/`), and its dependencies live in the separate `e2e` uv group. `make test-infra` runs `tests/infra_tests`: no stack, no browser and about ten seconds, so `make check` includes it, and `make typecheck` checks `tests/` and `tools/` with mypy strict. CI runs both from PR 6.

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
