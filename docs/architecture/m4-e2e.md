# M4 end-to-end test framework

Playwright (Python) and pytest, with pytest-xdist for parallel runs and Allure for the report. Decisions: [ADR 0021](../adr/0021-e2e-framework.md). It replaces the earlier M4 design and the unmerged `test/m4-framework` branch. Isolation rules come from [ADR 0004](../adr/0004-test-isolation.md).

## 1. Test shape

For the proof, cost and planned additions for each journey, see the [domain test plans](e2e-plans/README.md).

One facade object per test, setup through fixtures, page objects that expose locators, Playwright's `expect` for assertions. Four rules keep it safe in parallel:

- No global clearing (`db.clear_alerts()`). Each test owns its drones and checks only those.
- No global counts ("total is 0"). Filter to your own drone first, then count.
- There is no "create alert" endpoint. Alerts come from drones, so a fake drone raises them through the real pipeline.
- Fixtures are nouns (`skyhaul`, not `get_skyhaul`). Actions live on the component (`alerts.remove_filtered()`). Every test is in a class, and a class has no base class (rule 3 below).

Five rules shape every test and page object. The [`e2e-tests` skill](../../.claude/skills/e2e-tests/SKILL.md) is their single source, with the examples and templates.

1. Every page, panel, widget and row holds a `...Locators` class by composition, defined above it; only locators classes build locators, and the others hold only actions and flows. Tests assert on `x.locators.y`.
2. A panel gets a root `Locator`, never the `Page`; the page injects widgets that lie over it, such as a confirm dialog.
3. Every test under `tests/e2e/api` and `tests/e2e/ui` is in a test class, and the class has no base class.
4. A suite's setup is expensive (real drones), so group related tests that share it through class fixtures; a single-test suite is fine when nothing is worth sharing. What tests only observe is shared; a drone a test changes is its own. Each test passes alone and in any order, and none depends on another.
5. E2E covers happy paths and critical flows only. Enabled or disabled controls, controls hidden per role, labels, validation and formatting are proven by component tests.

```python
class TestAlerts:
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones):
        return suite_drones.reserve(2)  # launched together, one for each test

    def test_removed_alert_leaves_the_server(self, skyhaul, reserve):
        courier = reserve.take()
        reserve.lose_link(courier)
        alerts = skyhaul.dispatcher.ui.fleet.open().alerts
        alerts.filter_by_drone(courier.id)
        expect(alerts.locators.total).to_have_text("1")

        alerts.remove_filtered()

        expect(alerts.locators.rows).to_have_count(0)
        assert skyhaul.api.alerts.list(drone_id=courier.id) == ()

    def test_link_loss_raises_an_alert_the_dispatcher_acknowledges(self, skyhaul, reserve): ...
```

The last line checks the server through the API, so a UI that only hides rows cannot pass.

## 2. Layers

Each layer only knows the one below it. The browser is a layer of its own, on top of the core:

- `tests/infra` is the core: the API, the database, drones, the simulator, events, artifacts, and the facade `Skyhaul` with its `Actor`. It never imports Playwright or the browser layer.
- `tests/e2e/ui/infra` is the browser layer: pages, panels, widgets, the browser and its sessions, the browser fixtures (`fixtures.py`), and `UiSkyhaul` and `UiActor` (`facade.py`, `actor.py`), which extend the core's with a browser tab. It builds on the core and never on a suite.
- `tests/e2e/api` uses only the core. There `skyhaul` is a `Skyhaul`, which has no `ui`, so a browser in an API test is a type error, and no browser module or fixture reaches an API test. `tests/e2e/ui/conftest.py` gives a `UiSkyhaul` under the same fixture name.

`tests/infra_tests/test_layers.py` reads every import against these rules, and loads the API suites in a fresh interpreter to show that their code imports no Playwright module. The pytest-playwright plugin itself still loads with pytest, as every installed plugin does. Every class receives what it needs in its constructor and fixtures do the wiring. Only `Settings` reads the environment, so any piece can be replaced by a fake in the test infrastructure's own unit tests.

| Layer | Contents |
|---|---|
| Tests | `tests/e2e/ui/test_alerts.py`, `tests/e2e/ui/test_missions.py`, `tests/e2e/api/test_commands.py`, ... |
| Facade | `Skyhaul`: actors (`.admin`, `.dispatcher`, `.viewer`, `.new_actor(role)`), `.api`, `.drones`, `.sim`, `.db`, `.waiter`, `.events`. In `tests/e2e/ui`, `UiSkyhaul` adds `.ui`, `.signed_out_ui()`, `.new_visitor()` and a `.ui` on every actor |
| Services | `ActorUi` and its pages, `Actors`, `SkyhaulApi` (domain clients), `DroneFactory` and `FakeDrone`, `SimulatorControl`, `PostgresDb` and `RedisDb` |
| Parts | Panels, widgets, browser sessions, `HttpTransport` (httpx, auth, logging), `BrokerChannel` (pika and the Codec), `EventListener` (Socket.IO waits) |
| Config | `Settings` (with a frozen `Timeouts`) from the environment once per session, injected by fixtures, never imported |

**Three UI levels.** A *page* is a route you can open (`FleetPage`, `LoginPage`). A *panel* is a region of a page with its own root locator (user menu, fleet list, map, alerts, command form, command log, missions with its planner and mission detail; the simulation bar when a test needs it). A *widget* is a small reusable control (the `AppSelect` dropdown, the `ConfirmDialog` modal, a status chip). Pages are made of panels and panels use widgets, so one class serves every place that shows it. A row of a list is an object of the same pattern. Only what a test uses is there.

**Locators are separate from actions.** Above each page, panel, widget and row is its locators class, which it holds as `self.locators`. The locators class holds only members that return a `Locator`; the object holds actions, flows and accessors for its children. Neither asserts: tests assert on `x.locators.y` with `expect`, which waits. Only a page sees the `Page`. A modal lies over the whole page, so the page builds the `ConfirmDialog` and injects it. Rows are addressed by the id the API gave the test, so no `has=` filter has to reach outside a panel. `tests/infra_tests/test_locator_boundaries.py` reads the source and refuses a locator built outside a locators class, and `.page` or a `Page` import in a panel or widget.

Locators use roles and labels first and `data-testid` where text is not stable. The map is a canvas, so a drone is read from its label's `data-lat` and `data-lon`. Those carry the data the map was given and change even if the marker does not move, so movement is measured on screen: the label against the drone's home icon, which a pan leaves alone and a zoom only scales. The existing hooks were enough: no product code changed for the tests. API domain clients take a transport in their constructor, the same shape as the in-process Flask helpers had (`api_support`, deleted in phase 4 of the test architecture), so both suites read alike.

```python
class AlertsPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def remove_filtered_button(self) -> Locator:
        return self._root.get_by_role("button", name=re.compile(r"^Remove \d+ filtered alerts?$"))


class AlertsPanel:
    def __init__(self, root: Locator, *, remove_filtered_dialog: ConfirmDialog) -> None:
        self.locators = AlertsPanelLocators(root)
        self._remove_filtered_dialog = remove_filtered_dialog

    def remove_filtered(self) -> None:
        self.locators.remove_filtered_button.click()
        self._remove_filtered_dialog.confirm("Remove")
```

`page.open()` returns once the page is ready to use. For the fleet page that means signed in with the socket live, so a test can act and then watch the result arrive. `page.visit()` only navigates, for the cases where the app sends the browser elsewhere.

## 3. Browser, context and page

### The web UI in the stack

The E2E overlay has a `web` service (`deploy/web/`): the app built by Vite and served as static files by unprivileged nginx, which proxies `/api` and `/socket.io` (WebSocket included) to the API. The browser sees one origin, `http://127.0.0.1:28080`, as it does behind the Vite proxy in dev. `Host` and `Origin` pass through unchanged, because the API accepts a WebSocket only when they match, and the client-supplied forwarding headers are removed. The base images are pinned to a patch version, and the container is non-root and read-only with no capabilities, like the other services. Dev and the demo are unchanged. The image holds nothing specific to the tests, so M7 can start from it (TLS, security headers and the trusted client address are M7's).

A Vite dev or preview server was rejected: it is a development tool, would run from the checkout outside the isolation guard, and proxies differently from a real deployment.

The map asks a public tile service for its background. The browser answers every request that leaves the web origin itself (a transparent pixel), so a run does not depend on the internet.

### Lifetimes

The API limits sign-ins to 5 a minute per user and 20 a minute per address, and session refreshes to 30 a minute per address. All workers on a CI runner share one address. A refresh token is single use, so sharing one saved session between contexts makes the server revoke it as a replay.

| Object | Lives for | Why |
|---|---|---|
| Browser | one per worker, started by the first test that needs a page | Starting Chromium is the slowest step. A test that only calls the API starts none. |
| BrowserContext of a shared role | one per worker per role, made on first use | Signs in once through the context's own request client against the web origin, so its cookie jar holds a live session. Storage state is never saved, copied or shared. Never signed out. Replaced after a failed test, so a broken session cannot fail the tests after it. |
| BrowserContext of `new_actor` | the test | Its own user and session, so logout and session tests cannot touch the shared ones. |
| BrowserContext of `signed_out_ui()` | the test | No session and no recording: the only place a password may be typed (`LoginPage.sign_in` refuses elsewhere). |
| BrowserContext of `new_visitor()` | the test, and never reused by a rerun | No session and no password: the app starts the visitor's session by itself when its page opens. **Unrecorded** (no trace, video or screenshot): a visitor's access, refresh and CSRF secrets are issued inside the browser, where no scrubber has been shown to remove them from a recording. A failure still keeps the redacted browser log and the service log lines of the visitor's requests. |
| Page | one per test per actor used | A clean tab. An init script empties `localStorage` and `sessionStorage` at the tab's first load and not on a reload, so a toggle left on by one test cannot leak into the next. Cookies stay. |

The browser is started by the framework (`ui/browser.py`), not by pytest-playwright's `browser` fixture: that one adds a `[chromium]` suffix to test ids and cannot be asked for lazily with a defined teardown. `--headed` and `--slowmo` still come from the plugin.

**A shared context over a long run.** Every page load spends the refresh cookie and gets the next one. A tab is therefore closed only after its auth requests are answered; closing it sooner could leave the context with a spent cookie, and the API would end the session when it came back. The 15-minute access token lives in the page's memory only. A new tab gets a new one from the cookie, which lives 7 days from the sign-in, and a tab that stays open refreshes itself a minute before expiry. Checked by hand against the E2E stack with the framework's own sessions: 100 tab loads in one context, a quarter of them closed while the refresh was still in flight, all answered 200; a context that loaded again after 16.5 idle minutes, and a tab that stayed open across the expiry, both kept their sessions.

**Refresh limit.** Each page load calls refresh once, so four workers loading pages faster than every eight seconds would hit 30 a minute. The three auth limits are therefore settings (`LOGIN_LIMIT_PER_IP_EMAIL`, `LOGIN_LIMIT_PER_IP`, `SESSION_LIMIT_PER_IP`) with today's values as defaults, raised only by `deploy/compose.e2e.yaml`. The limits themselves stay proven by the API integration tests. Through the web container every browser has the proxy's address, which is one more reason those limits are raised here.

## 4. Fixtures and actors

Fixtures build the object graph. Tests never construct infrastructure classes, and never handle settings, URLs, namespaces or timeouts: those are injected into the classes that use them. `tests/infra_tests/test_test_code_boundaries.py` reads the source of `tests/e2e/api` and `tests/e2e/ui` and fails if a file asks for a wiring fixture or builds a framework class, has a test outside a `Test...` class, or has a suite with a base class.

Tests and their suites use only these:

| Fixture | Scope | Gives |
|---|---|---|
| `skyhaul` | function | The facade: actors, visitors, drones in this test's namespace (opened by their first use), mission waits, the session probe, the HTTP edge probes (`edge`), simulator, databases, waiter. |
| `skyhaul_api` | session (per worker) | The worker admin's `SkyhaulApi`, for class and module setup and server-side checks. |
| `skyhaul_db` | session (per worker) | `postgres` and `redis` named queries (`skyhaul.db` is the same object). |
| `suite_drones` | class | A `DroneFactory` bound to the class's own namespace (`suite_namespace`). |
| `suite_actors` | class | Users the class owns (`new(role)`), retired with the class. |

The rest is wiring: `settings` (fails fast and names every missing variable), `api_sessions` (fails fast if the stack is not ready), `edge_probes`, `waiter`, `actor_factory`, `shared_actors`, `actors`, `simulator`, `namespaces`, `codec`, `drone_factory_for`, `staff_workspace` (`skyhaul.drones` and `skyhaul.sim`: the test's namespace, drones and simulator control, all opened by the first use) and `live_events` (`skyhaul.events`); for the browser, in `tests/e2e/ui/infra/fixtures.py` and only in the UI suites and the canary, `browser_host`, `session_factory`, `role_sessions` and `artifacts_workspace` per worker, and `browser_artifacts` and `browser_scope` per test. A test takes no Playwright fixture (`page`, `context`, `browser`) and imports only `expect` from Playwright; the same check refuses both, and any fixed sleep or `networkidle` wait.

### Actors

An `Account` is one signed-in user (`user`, `api`, `credentials`) and lives as long as the worker or the test that made it. An `Actor` is an account as one test acts through it: `.user` and `.api`. In `tests/e2e/ui` it is a `UiActor`, which adds `.ui`, the app in a browser tab of this user's own, opened the first time it is asked for. Two actors can have tabs open at once. Actors are composed, not inherited: `Skyhaul` receives an `Actors` provider and the test's browser tabs in its constructor.

| In a test | Actor | Lives for |
|---|---|---|
| `skyhaul.admin` | The worker's admin. Every test starts here: `skyhaul.api` is `skyhaul.admin.api` and `skyhaul.ui` is `skyhaul.admin.ui`. | The worker |
| `skyhaul.dispatcher`, `skyhaul.viewer` | The worker's actor of that role | The worker |
| `skyhaul.new_actor(role)` | A new user with its own session and context, for logout and session tests | The test |
| `skyhaul.as_user(account)` | A session and context of the test's own on a suite user (`suite_actors`). Signing it out ends only that session. | The session: the test; the user: the class |
| `skyhaul.new_visitor()` | An anonymous visitor of the public demo: `ui`, `api`, `user`, and waits for its own simulation. No password, no staff user. | The test; never shared or reused by a rerun |

`skyhaul.signed_out_ui()` is not an actor: it is a tab with no session for the login form, used with a new actor's `credentials`.

- A shared actor is created through the admin API with a generated password and signed in **the first time a test uses it**, then reused. A run costs one sign-in per role a worker uses, plus one per worker for the bootstrap admin. Shared actors are deactivated at the end of the worker's session. A test must never sign one out or change its user.
- **Switching actors signs nobody out.** Each actor has its own token and transport, and the transport keeps no cookies, so a sign-in never presents another session's refresh cookie (which the API would revoke).
- A **new actor** is a new user, so nothing done to it can reach a shared one. It is deactivated at test teardown; a failure there is a teardown error beside the test's result.
- **Long runs.** Access tokens live 15 minutes. The transport asks for the token on every request, and it signs in again 60 s before expiry (it does not use the single-use refresh cookie).
- **A visitor** (`tests/e2e/ui/infra/visitor.py`; the API-only visitor and the clean-up of every visitor are in `tests/infra/visitor.py`) is new for every call and never shared. Its tab is a context of its own with no session; opening `/` makes the app start the session by itself (`POST /auth/visitor`) and, with it, the default five-drone patrol. Its `api` is the same session: `VisitorAccess` (`tests/e2e/ui/infra/visitor_access.py`) hears the access token in the answers the context receives (`/auth/visitor`, `/auth/refresh`), registers it with the redactor and hands the newest one to the API client. There is no second login, no copied refresh cookie and no password. It has **no simulator control handle**, and nothing in the framework creates, resets or names an `sb` namespace: the server's sandbox manager allocates them and `visitor.api.sandbox.current()` reports them (`make test-infra` fails on a visitor that gains a simulator or namespace import, and on any `sb...` namespace written in `tests/infra`, `tests/e2e/api` or `tests/e2e/ui`). Teardown stops the visitor's simulation through the visitor's own API (`DELETE /sandbox`, idempotent), also after a failure, and only then closes the context. The visitor limits (`VISITOR_LIMIT_PER_IP`, `VISITOR_DAILY_LIMIT_PER_IP`, `SANDBOX_DAILY_PER_IP`) are raised by the E2E overlay, which also turns the sandboxes on (below).
- **Staff setup is lazy.** The test's own namespace, its drones and the simulator control (`skyhaul.drones`, `skyhaul.sim`) are opened by their first use (`infra/workspace.py`). A visitor's test touches none of them, so it resets and cleans no staff namespace and never calls the simulator's control API.

### Drones

`skyhaul.drones` is a `DroneFactory` bound to the test's namespace, which is reset and opened by the first use (a test that never asks, such as a visitor's, opens none). `register()` adds a drone that nobody simulates. `launch()` spawns one in the simulator, registers it and returns it once it is live (the API shows it landed). It waits up to the slow-operation timeout, which a test may override with `launch(timeout=...)`. `take_off(drone)` returns once it hovers; a landed drone reports no position, so it is not on the map before that. `lose_link(drone)` injects a link loss through the simulator and returns the `LINK_LOST` alert the system raises. `reserve(n)` is for a suite whose tests change their drones: it launches `n` together, so the slow first telemetry is waited for once, and `take()` gives each out only once. When the reserve is empty, as on a rerun, it launches another. A reserve drone's link is cut with `reserve.lose_link(drone)`, because the test's own simulator access is limited to the test's namespace. `fake()` registers a drone that the test plays itself (section 5) and returns it once the API shows it landed with its battery; `raise_alert(fake, code)` has it raise one and returns the stored `Alert`, whose id addresses the page's row.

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
- **Suite data is read-only for tests.** A test that changes it makes its siblings depend on the order they run in, and a rerun would find it changed. Such a test takes its own drone: from the suite's `DroneReserve`, or with `skyhaul.drones`. Data that moves by itself is not read either: a command nobody answers turns `TIMED_OUT` while the class runs.
- **One worker per suite.** A class that uses `suite_namespace` or `suite_actors` is put in an `xdist_group` of its own, so `--dist loadgroup` sets it up once. A group named on the test wins. Without `loadgroup`, each worker sets up its own copy: slower, still isolated.
- **Reruns.** A rerun gets a new per-test namespace but keeps the class's data, because the class is not set up again.

## 5. Test data

The most reliable way to put the system in a state is to use the entrances production uses, minus the physics. In order of preference:

| Tool | What it does | Used for |
|---|---|---|
| API setup | Registers drones, sends commands, creates missions, acknowledges and removes alerts over HTTP. | Every precondition that has an endpoint. Never drive the UI to set up a test. |
| `FakeDrone` | Publishes contract-valid telemetry through `skyhaul_contracts.Codec`, sends a heartbeat every second while it is on, and answers commands as scripted: ACK (the default), NACK, no reply, or either of the first two later. Sets battery, flight state and position at once, raises any alert and reports a mission. | Most UI tests: alerts, battery, command results, positions, mission launch. Exact and instant. |
| Real simulator | Spawned drones with real flight, battery drain and injected faults through its control API. | A small `@pytest.mark.real_sim` set: live movement on the map, one command journey (arm and take off), one fault (link loss), a command sent during that outage that ends TIMED_OUT (API level), a mission flown to its end and one aborted back home, and a visitor's own simulation (it starts by itself, takes an injected NACK, is restarted and stopped; the simulator is the E2E stack's own, driven by the API's sandbox manager, never by the test). Later: a journey per remaining fault. `make test-infra` refuses a suite that launches a simulated drone without the marker. |

Everything still flows through the real ingestor, database, Redis and Socket.IO, so a `FakeDrone` test is still end to end. Only the drone is replaced, and it is a separate system behind the message contract anyway. Database writes are not a way to set tests up: they would skip the code under test and fight parallel workers.

### Database access: `infra/db`

`PostgresDb` (`postgres_db.py`, a session opened read-only, as the API's database role, which has no DELETE or TRUNCATE) and `RedisDb` (`redis_db.py`) are injected like every other client and reached as `skyhaul.db.postgres` and `skyhaul.db.redis`. They expose named queries (for example "the audit entry for this alert" or "the live state of this drone"), never raw SQL in a test.

- **Read to verify** what the API does not show: audit rows, soft deletes, telemetry rows, Redis live state and what a sandbox left behind when it stopped (`namespace_rows` counts a namespace's drones, missions, commands and alerts, deleted ones too; `sandbox` is its terminal row; `sandbox_keys` lists its drone-state and rate-limiter keys, by one `SCAN` each, for a sandbox namespace only). Rows and drone-state keys are asserted after the stop too: telemetry still queued then brings no key back ([issue #149](https://github.com/amiel349/skyhaul/issues/149)).
- **Write only** where nothing else can create the state (for example ageing a row to test expiry), only on rows of the test's own namespace, and with a comment saying why.
- **Never clear tables or flush Redis**: other workers are using them.
- Connection settings come from `Settings` (`E2E_DATABASE_URL`, `E2E_REDIS_URL`) with no defaults; passwords are never logged.

```python
drone = skyhaul.drones.fake(name="Courier 1", battery_pct=55)
drone.on_command("GOTO", reply=Nack("MISSION_ACTIVE"))  # script the answer
drone.fly_to(GeoPoint(lat=32.08, lon=34.79))  # a heartbeat and a POSITION, no physics
alert = skyhaul.drones.raise_alert(drone, "LOW_BATTERY")  # the stored alert, with its id
received = drone.wait_for_command("GOTO")  # what reached the drone
```

An ACK only means accepted, as the contract says, so it changes nothing: a test that wants the drone armed or flying says so. A fake drone is on until its factory closes, with the test (`skyhaul.drones`) or with the class (`suite_drones`).

### How a fake drone hears only its own commands

The simulator consumes one durable queue, `drone_sim.cmd`, bound to every drone. A second consumer on it would split the commands between the two, so the fake drones never touch it. They need no change to the product's topology, because `fleet.cmd` is a topic exchange: every queue gets its own copy of each message that matches its bindings, and consumers compete only inside one queue.

| Rule | Effect |
|---|---|
| Each radio declares a queue of its own, `e2e.drone.<namespace>`, exclusive to its connection and deleted with it. | Nothing is shared, so nothing is taken from anybody. |
| It binds `drone.<id>.*` for each of its fake drones, never a wildcard drone. | It hears its own drones only, other workers' included in nobody else's queue. |
| The simulator still gets its copy of a fake drone's command. It does not know the drone, so it counts it and stays silent (ADR 0006). | Only the fake answers. Fake ids come from the namespace's own range (`-d901` up), which the simulator never spawns. Its log has one "unknown drone" warning per such command, which is expected. |
| The queue holds at most 1,000 messages and drops the oldest. | A stuck fake can never push back on the API's publisher, as `drone_sim.cmd` (reject-publish) would. |

**Least privilege.** The fake drones sign in as `skyhaul_e2e_drone`, which `tools/e2e_stack.py` creates on every `up` (the password is generated into `.env.e2e` and passed to `rabbitmqctl` on standard input, never on a command line). It may configure `e2e.drone.*` queues only, write to those and to `fleet.telemetry`, and read those and `fleet.cmd`. So the broker itself refuses it the simulator's and the ingestor's queues, a publish to `fleet.cmd` and a publish through the default exchange: it cannot send a command, and no test can set anything up through the command side of the interface.

### The radio: one thread, no polling

`DroneRadio` is one thread for all the fake drones of one factory. It owns the `BrokerChannel` (a pika connection belongs to one thread) and all the drones' state, so there are no locks around a drone. It blocks in `process_data_events` until a command arrives, a call from the test wakes it (`add_callback_threadsafe`, pika's one thread-safe method) or its next job, such as a heartbeat, is due; with no job it blocks without limit. A test's call (`set_battery`, `on_command`, ...) returns once the broker has confirmed what it sent. A failure on the thread ends every blocked wait for a command, is raised by every later call, and is raised again when the factory closes, so a test fails even if it touched the fake no more. For `suite_drones` that last report is a teardown error of the class.

## 6. Parallel runs

Python has no Playwright runner of its own, so parallelism comes from two layers.

| Layer | How | Isolation |
|---|---|---|
| Workers on one machine | `pytest -n 4 --dist loadgroup` | Shared stack. Each test owns a fresh namespace and asserts only on its own drones and alerts. |
| CI shards | A matrix of jobs, each with its own stack; tests split by recorded duration (pytest-split) | Separate machines and stacks, nothing shared. |
| Serial group | none | Visitor sandboxes need no group. Their limits are per address, but the E2E overlay raises them like the auth limits; each visitor's namespace, session and context are its own; and the visitor tests together need about 15 sandbox drones at most, under the cap of 40 (5 by default, 10 per run at most). The address, the API's worker pool, the broker and the capacity are shared: capacity at the boundary is covered by a real-database integration test, not here. Login and logout tests need no group either. |

**pytest is capped below 9.2.** pytest 9.2 renamed the attribute that pytest-xdist 3.8 sets for a group, so `--dist loadgroup` silently ignored every `xdist_group` and spread the group over all workers. Lift the cap when an xdist release supports 9.2; `tests/infra_tests/test_suite_fixtures.py` fails if grouping stops working. Group suffixes (`@group`) are left out of the results file, so its ids match `quarantine.yaml`.

CI is one job at four workers. Add shards when the job passes about eight minutes.

### One stack per run

The E2E stack is its own Compose project, `skyhaul-e2e`: its own containers, volumes, networks, API image and host ports (API 28000, Postgres 25432, RabbitMQ 25672, Redis 26379, simulator 28100, all on 127.0.0.1). It runs beside the dev stack and never sees dev data. `tools/e2e_stack.py` owns it:

- The project name is a constant passed with `-p`. No make variable or shell variable can change it, so the destructive commands cannot be aimed at the dev project.
- Compose runs with a clean environment, because a shell that exports the dev `.env` would otherwise override the E2E env file.
- Before starting, the resolved config must publish only E2E ports on 127.0.0.1 and own all its volumes, networks and named images.
- Secrets are generated by `scripts/gen-env.sh` into the git-ignored `.env.e2e` and never printed. The first admin is created from it by a one-shot `e2e-admin` service.
- **The visitor sandboxes are on in this stack and nowhere else.** The overlay sets `SANDBOX_ENABLED=true` and points the API's `SIM_CONTROL_URL` at `http://drone-sim:8100`, the stack's one simulator, on the project's default network, with the stack's generated control token (`SIM_CONTROL_TOKEN`, the one the framework's simulator control also uses). Nothing new is published, the demo profile's simulator (`drone-sim-demo`, which would consume the same command queue) is not part of the config, and dev, the demo and a plain `docker compose up` read `compose.yaml`, where they stay off. The guard checks it in the resolved config: sandboxes on only in the API, the control URL is exactly the E2E simulator, one control token shared by the API and the simulator, no `drone-sim-demo`, and every service publishes only its own E2E port. Its messages name a setting and never its value. Not covered: the demo simulator's private network, which is a property of `compose.yaml` and the M7 deployment, not of this stack.
- **A stranger at `/` is a visitor here.** With the sandboxes on, the app creates a visitor session for a browser with no session instead of showing the login form, as the demo does. A test that wants the login form opens `/login` (`LoginPage.visit()`), which never creates a visitor and sends a signed-in browser to the fleet.

A run owns its stack for its whole duration: one run at a time per stack, and in CI a new stack for every job. Locally the stack is kept between runs, so tests must pass against a used database (fresh namespaces and users). `make e2e FRESH=1` first deletes the E2E volumes and secrets (and only those), then starts a new stack. `make e2e-down` keeps the database; `make e2e-down FRESH=1` does not.

**Tests that need an empty system.** Namespaces cannot give a test an empty fleet or a global count. Such a test is marked `skyhaul_empty_system`, is left out of the parallel run and runs alone in its own CI job on a new stack. The marker is registered and its job added with the first test that needs it; until then, strict markers refuse it.

### Retries and quarantine

| Rule | How |
|---|---|
| Up to 3 attempts per E2E test in CI (both jobs) | 2 reruns through pytest-rerunfailures. Off by default locally; `E2E_RETRIES=1` (or `--skyhaul-retries`) turns it on. Never applied to `tests/infra_tests`. Each attempt gets a new per-test namespace; a class's suite data is kept. |
| A fail-then-pass is flaky, never passed | Listed in the terminal summary and, with `--skyhaul-results`, in a JSON file (`make e2e` writes `e2e-results/main.json`): every test's outcome (`passed`, `failed`, `skipped`, `flaky`), attempts, quarantine state and redacted first error. Only the xdist controller writes it, atomically. The weekly quarantine bot reads it. |
| Quarantine | `tests/quarantine.yaml`: test id, state (`flaky` or `skip`), date, reason, links. A `skip` needs a GitHub issue link. A bad entry, a duplicate or an id that names no test stops the run with a message. |
| Markers | `skyhaul_flaky(reason)` and `skyhaul_skip(reason, issue)`, registered with strict markers. The file applies them; they may also be written on a test. `skyhaul_skip` without a reason and issue link fails collection. |
| What runs | `make e2e` skips both states, so each stays visible with its reason. `make e2e-flaky` runs only the flaky ones; an empty set passes. In CI the flaky job starts no stack for an empty set. A main run in which every test was skipped fails (exit code 5), so quarantining or skipping everything cannot turn it green. |
| Changing the file | In a pull request that a person merges. [The quarantine bot](#the-quarantine-bot) may propose to add an entry or to move one from `flaky` to `skip`. [The flaky-test agent](m6-flaky-agent.md) may propose to remove one, together with a proven fix. No test run writes it. |
| Leaving quarantine | A person decides, by merging a reviewed pull request, after investigating. The pull request may be the flaky-test agent's, with its fix and its proof. |

A `[case]` id is checked against the collected cases, except when the command line names single tests (`file.py::test`), because then not every case is collected. The file and function of every id are always checked, from the source.

## Waiting and timeouts

No test sleeps. There are three kinds of waiting:

| Waiting for | Use | How it waits |
|---|---|---|
| UI state | Playwright's `expect`, used directly (never wrapped) | Playwright retries the assertion. |
| A pushed event (Socket.IO) | `skyhaul.events.listen(actor, drone, ...)`, then `wait_for` or `wait_for_command_end` | Blocks until the listener is notified. It does not poll. |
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
| `ui_expect` | 10 s | Playwright `expect` (set once per worker, in `browser_host`) and a page action's wait for its element |
| `http` | 10 s | One network call: HTTP, the browser's sign-in, a database or Redis query |
| `event` | 10 s | A pushed event |
| `poll` | 10 s | `Waiter` |
| `slow_operation` | 30 s | A wait known to be slow, such as a new drone's first telemetry, a take-off, anything a flight has to do (`drones.wait_for_flight`) or a link loss being noticed, and a page navigation |
| `test` | 90 s | One E2E test with its fixtures. Applied to E2E tests only; the other suites keep their 30 s default. A test's own `timeout` marker wins. |

`E2E_TIMEOUT_MULTIPLIER` (default 1.0, must be positive) scales all of them for a slow machine.

### Live events

`EventListener` connects to `/fleet` with an actor's access token (in the `auth` payload, never the URL) and returns once the server has put it in its rooms, so a listener opened before an action misses nothing the action causes. It is opened for named drones and drops every other event before buffering it: other tests' traffic can neither match a wait nor fill the buffer. The buffer is bounded (2,000) and keeps what arrived before the wait; nothing is consumed, so the order of waits does not matter. It never reconnects, because events pushed while it was away would be lost. A disconnect or an overflow fails every wait that has no match, and fails the test when the listener is closed, even if no wait noticed. Events that name no drone (`alert.removed`, `sandbox.updated`) are dropped; a test that needs them adds how they are owned.

The E2E overlay alone shortens the ingestor's `COMMAND_TIMEOUT_S` from 10 s to 3 s, so the `TIMED_OUT` outcome is proven without a long wait.

## 7. Artifacts

| Artifact | When | How |
|---|---|---|
| Playwright trace | kept on failure | One per context the test used. Tracing is started and stopped for each test, not in chunks (see below), after the context signed in. Test source files are not embedded. |
| Video | kept on failure | Recorded per page, deleted after a pass. |
| Screenshot | kept on failure | Full page, one per tab, taken before anything closes, with password fields masked. |
| Browser log | attached on failure | Console errors, uncaught exceptions, failed requests and error answers, with the API's correlation id. |
| Framework log | always, attached on failure | Every API call, broker message, awaited event and browser API call with the correlation id, method, path, status and duration. Never headers, cookies, tokens or passwords. |
| Service logs | attached on failure | API and ingestor lines filtered by the test's correlation ids (below). |

Artifacts go to the Allure report and, with `--skyhaul-artifacts=DIR` (`make e2e` uses `e2e-results/artifacts/main`), to `DIR/<test>/attempt-N/`. A rerun does not overwrite why the first attempt failed. A test whose only failure is in the teardown of a fixture that closes after the tabs keeps no browser artifacts.

**Service logs** (`artifacts/service_logs.py`). At the first failed phase of an attempt, the API and ingestor log lines are read from a little before the test started. A line is kept only if its `correlation_id` or `request_id` is one the framework log recorded for this attempt, and only its allowlisted fields with plain values; other tests' lines, lines that are not JSON and unknown fields are dropped. Every string, `msg` and `exc` included, is redacted with the stack's secrets registered, then the leak check reads the result: if it finds anything, the log is withheld. A failure to read the logs, a timeout included, leaves a note and never changes the test's result. The tests know nothing of this: `make e2e` tells the run where the logs are (`E2E_SERVICE_LOGS`, set by `tools/e2e_stack.py run`), and only that tool knows about Docker. Today the ingestor puts a correlation id on almost none of its lines, so in practice the lines are the API's.

**Why not trace chunks.** A chunk of a long tracing run carries the whole network log since tracing started. On a shared context, one failed test's trace would hold the requests, tokens and answers of every test before it, and grow all run.

**Redaction** happens before anything is written:

- Passwords and tokens travel as `Secret`, so a traceback that prints a function's arguments shows `Secret(****)`. Errors from httpx, psycopg and the browser's sign-in are re-raised without their frames.
- Every pytest report (traceback, captured output) is redacted before the terminal, JUnit XML or Allure read it.
- Allure builds failure messages from the raw exception, so its file writer is replaced with a redacting one. The run stops if there is no writer to replace.
- The redactor removes registered values, also JSON, URL, form and base64 encoded, and anything shaped like a credential. Tokens and cookies are registered as the browser receives them.
- A binary attachment is withheld unless those exact bytes were checked and approved (`artifacts/publishing.py`).
- pytest-playwright's own `--tracing`, `--video` and `--screenshot` are refused: they would write unscrubbed files.

**Traces** hold headers, cookies, bodies, WebSocket frames, DOM snapshots and every action's arguments. `artifacts/trace_scrubber.py` unpacks every member, registers each credential found in a known place (a header, a cookie, a token field) so that its other copies are found too, rewrites JSON value by value so the file still opens in the trace viewer, and redacts other text. Then `artifacts/leak_check.py`, which shares no rewriting code, reads the finished zip: registered values, JWTs, bearer tokens and session cookies, also inside base64, and credential fields that still have a value. If it finds anything, or a member is of a kind it cannot inspect (an unknown binary, a nested archive), or the zip is damaged, the trace is **withheld** and a note says why.

**Pictures.** The pixels of a video or screenshot cannot be searched, so the rule is that no secret is ever on screen. The app shows no token, a password field shows dots, and no recorded tab ever gets a password: sign-in happens through the context's request client before recording starts, the login form is used only in the unrecorded `signed_out_ui()`, and a sentinel hears any value typed into a password field of a recorded context and then withholds that tab's trace, video and screenshot. When the sentinel cannot be asked, it assumes the worst. Their bytes are still searched.

**Unchecked recordings** stay in one private directory (mode 700) per run, owned by the process that runs the session: xdist's controller, or pytest itself without xdist (`artifacts/recordings.py`). Each worker writes into a folder of its own inside it and removes that with its session. The Playwright driver is started with `TMPDIR` inside the worker's folder, so its traces in progress, video artifacts and the browser's profile are there too. The controller removes the whole directory when the session ends, so a worker that was killed leaves nothing. If the controller itself is killed (or the machine stops), the directory stays in the system's temporary folder, readable by its user only, until it is deleted by hand or by the system.

**Sign-out** is proven against the server: the browser's refresh credentials are copied before it (registered with the redactor as they are read) and presented afterwards. The refusal must be 401 `session_invalid` with the audit reason `revoked`, and the same question about the user's other session must be accepted (`api/session_probe.py`).

Allure shows steps, attachments and history in one page. CI credentials are generated for each run and the stack is thrown away afterwards, which limits what a missed secret could be used for; it does not replace scrubbing, because the repository is public.

## CI

`.github/workflows/e2e.yml`, with `contents: read`, no repository secret, actions pinned by commit and checkouts that keep no credentials.

| Job | Runs on | Does |
|---|---|---|
| E2E main | pull requests that `scripts/ci-changes.sh` marks `e2e` (services, web, contracts, deploy, tests, tools, dependency files, `Makefile`, `.github`, and anything it does not know), every push to `main`, nightly, on demand | a fresh stack with images built from the checkout, the pinned Chromium, the suite on 4 workers with up to 3 attempts; 25 minute limit |
| E2E flaky | `main`, nightly, on demand; never a pull request, so it cannot block a merge, and a failure does not turn the run of `main` red | `tools/flaky_quarantine.py` collects with `--skyhaul-set=flaky` (the file and markers both count). With nothing selected, no stack starts. Otherwise as above, with the flaky set |

The unit CI job (`ci.yml`) type-checks `tests/` and `tools/` and runs `tests/infra_tests` whenever tests, tools, deploy, dependency files or the E2E skill change.

**After the run**, in both jobs: the Allure report, the gate, the uploads, the history, and `make e2e-down` whatever happened. The same steps run locally: `make e2e-allure-cli e2e-report e2e-gate SET=main` (Java and gitleaks needed).

**The report** (`tools/allure_report.py`) is made by the Allure command line tool 2.46.2, downloaded and refused unless it has the pinned SHA-256. It runs without the job's environment, and what it prints is redacted and leak-checked first. Its trend history is the `history` folder of the previous report, kept in the Actions cache: restored by any run, saved only by runs of `main` (never a pull request or a canary run), and only as a copy of what the gate staged. Main and flaky keep separate histories. There is no GitHub Pages: download the report artifact and open it with `allure open`.

### Upload safety

Nothing unscrubbed is uploaded. `tools/upload_gate.py` is the one way out: it removes the old staging folder, checks each file of the results JSON, the report, the failure artifacts and the history, and writes `e2e-results/upload` only if every one passed, from the very bytes it checked. Upload steps run only if the gate step succeeded and read only that folder.

| File | Passes only if |
|---|---|
| Text (`.json`, `.txt`, `.html`, `.js`, `.css`, `.csv`, `.properties`, `.xml`, `.svg`) | UTF-8 without NUL, and clean for the leak check with the stack's generated secrets as known values |
| Screenshot, video, trace | its SHA-256 is in the run's approvals (`e2e-results/approved/<set>`, written by the framework as it approves a binary: a trace after scrubbing and verification, a picture only of a tab no password was typed into), its bytes are of the kind its suffix says, and they are clean for the leak check. A trace is opened: no duplicate, damaged or encrypted member, every member a known picture or font or clean text |
| The report tool's assets | byte for byte a file of the report made by the same verified tool from no results, so it cannot hold anything of the run; still searched for the stack's secrets |
| Anything else: another suffix, a symlink or special file, an unreadable file, a name that holds a secret | never |

Then gitleaks scans every text that passed, the members of the traces unpacked, and the printable parts of binaries, under names of the gate's own, ignoring `gitleaks:allow` comments. A gitleaks that is missing or fails refuses the upload too. The gate prints file names and rules, never values. The approvals hold digests only and are not uploaded. Container logs and `.env.e2e` are never sources. If the stack does not start, `tools/safe_output.py` prints the last lines of its containers only after redaction and the leak check; otherwise it prints that they are withheld.

| Artifact (`N` is the run attempt) | Main | Flaky |
|---|---|---|
| `e2e-main-results-attempt-N` / `e2e-flaky-results-attempt-N` (the results JSON) | 14 days | 30 days |
| `e2e-main-report-attempt-N` / `e2e-flaky-report-attempt-N` (the Allure report) | 14 days | 30 days |
| `e2e-main-failures-attempt-N` / `e2e-flaky-failures-attempt-N` (every failed attempt, a flaky test's first one included) | 7 days | 30 days |

The report embeds the attachments of failed tests, so copies of them also live as long as the report.

**The canary** (`tests/canary/`) fails on purpose after using the page and the API, to show that a failure leaves a trace, a video, a screenshot and filtered service logs that pass the gate. It runs only when asked for: the workflow's `canary` input (the run ends red, its artifacts are named `e2e-canary-...` and it saves no history), or locally `make e2e CANARY=1` (`ARGS="-k canary"` for it alone). Without `--skyhaul-canary` it is deselected even when pytest is aimed at all of `tests/`.

### The quarantine bot

`.github/workflows/e2e-quarantine.yml` runs `tools/quarantine_bot/` on Mondays, after the nightly run, and on demand (a manual run is a dry run unless `dry_run` is unticked; a dry run runs only the job that cannot write, and prints the decision and the change to the file). It reads the results JSON of the E2E workflow's runs created in the last 7 days. It has not run in CI yet.

| Rule | Detail |
|---|---|
| One proposal | At most 20 changes, moves first. Apart from them, at most 20 new issues for failing tests; tests that have one take no place. The log says how many wait for a later run. |
| main to `flaky` | A test whose outcome is `flaky` (failed, then passed) in 3 runs is added, with links to up to 5 of them. Each added test gets an issue, linked first in its entry. A test that fails every attempt is not moved: it stays red. If an added test also failed outright, the pull request says so. A parametrized test is added case by case. |
| Failing on main | A test that `failed` in 3 runs of main, and is neither listed nor being added, gets an issue and nothing else: it stays in the main job. With only such tests there is no branch and no pull request. An open bot pull request holds these issues back too, and failures that age out of the window meanwhile get none. |
| `flaky` to `skip` | A `flaky` entry whose test `failed` in 3 runs of the flaky job moves to `skip`. An entry without `[case]` covers every case; a failure of a case counts for it only if it passes the decision rule below for that case too. A test that is flaky only by a marker on it is reported in the log and left to a person. |
| One count per run | Of each run, the bot takes one results file per job: that of the earliest attempt with a usable one. Running it again by hand adds no second count and replaces nothing. |
| Nothing else | Right before the commit, `invariant.py`, which shares no code with the rules or the editor, compares the old and new file: only new `flaky` entries at the end, and `flaky` to `skip` with at most one issue link of this repository added. No removal, no other edit, no lost comment. The new file must also load with `load_quarantine`. |
| A person's decision sticks | From the history of the file along main's first parents, the bot knows the last commit that added, changed or removed each entry. A run counts for a test only if the commit it tested contains that change. So a run that started before a removal and finished after it, or is re-run later, counts for nothing. Releasing or relaxing the entry of one case restarts that case even under an entry for all cases. Commits decide, not clocks. A version of the file that cannot be read may hide such a change, so after one only runs of commits that contain the first readable version after it count, for every test; a history that ends unreadable is refused, and so are a shallow clone and a checkout that is not the tip of main. |

**What it trusts.** Only runs of `e2e.yml` whose repository and head repository are this one (a fork's branch may be called `main` too), on `main`, started by `push`, `schedule` or `workflow_dispatch`, finished, for a commit in main's history. Of their artifacts, only those named `e2e-main-results-attempt-N` and `e2e-flaky-results-attempt-N`. Their content is untrusted data: downloaded into memory under a size limit, from the storage address by a client that holds no token; nothing is extracted or run; only `main.json` or `flaky.json` is read, under limits on size and zip entries; it must pass the results model strictly, with a known `schema_version`, the right run set and a finished test run. A test id counts only if it is exactly one that pytest collects from the checkout, `[case]` included (`load_quarantine` cannot check a case), and is made of plain characters. No other text from an artifact reaches the file, an issue, the pull request, the commit message, the branch name or the log. A refused artifact is reported and ignored; an expired or missing one is reported. A failed API call, a list with a missing page, or pages that do not agree (the total changes, an item repeats, more items than the total) fails the run with nothing changed.

**Two jobs, so that nothing that installs the test dependencies or collects tests can write.**

| Job | Token | Does |
|---|---|---|
| `decide` | `contents`, `actions`, `issues`, `pull-requests`: read | Installs the `e2e` group, collects the tests, reads the evidence and the git history, decides. A dry run ends here. A real run with a change or an issue to open puts the decision out as a job output. |
| `propose` | `contents`, `pull-requests`, `issues`: write | Only for a real run with a decision. A fresh runner that installs only the `quarantine-writer` group (`httpx`, `pydantic`, `pyyaml` and what they need, checked against the hashes in `uv.lock`; no project, no other group) and runs `python -m tools.quarantine_bot.propose`. It imports no pytest, `conftest.py` or plugin: of `tests/` only the reader of the quarantine file, which reads test files as text. A test imports the entry point in a fresh interpreter and checks this. |

The decision is one line of JSON, and **the writer takes it as untrusted**: a strict schema with no other field and no free text; at most 20 changes, 5 run ids each and 64,000 characters; whole-number run ids and counts; plain test ids. A move names an entry only: the writer takes its links from its own checkout, and refuses a move of anything but a `flaky` entry. The writer checks out **the default branch, never a ref from the decision** (it runs what it checks out, and a commit id from the other job could be anyone's, a fork's pull request included). It then requires that checkout and main's tip to be exactly the base commit of the decision, and runs the invariant and `load_quarantine` there.

*What a compromised `decide` job could still do.* Its token only reads. Through the decision it can make `propose` offer **only changes the invariant allows**, in a pull request that a person reviews: new `flaky` entries, or listed `flaky` entries to `skip`; and it can make it open issues with the bot's own text for real test names, at most 20 a run. It could invent the evidence: run numbers, counts, which tests, and a `[case]` that does not exist (the writer collects nothing, so it checks the function, not the case; after a merge, such an entry stops the E2E runs with its name). It could also hide changes, or put out nothing. So the reviewer opens the run links. Outside the decision, any job that runs on main can write to the repository's Actions cache whatever its permissions, as the jobs of `e2e.yml` can today; neither bot job restores a cache.

**Delivery.** A pull request that a person merges, from a new branch `bot/e2e-quarantine-<run>-<attempt>`, made through the API: no git credential, no push to `main`, no merge, no force, no delete. **While such a pull request is open, the bot does nothing:** one from a branch of this repository named exactly like that, into the default branch. Its author is not asked, because after a failed run a person opens it from the bot's branch by hand, and that one must count. A fork's branch, another name or another base does not count. The log names the pull request that stopped the run.

Every entry the bot adds, and every failing test, gets an issue, so a `skip` of a bot entry reuses the one it was added with. A closed issue is reused for an addition or a failing test only if it was closed within the 7-day window; an older one says nothing about these runs, so a new one is opened. A `skip` needs an issue. An entry that already links to one keeps it; if it is an issue of this repository, the bot reads its state. Otherwise the bot uses its own earlier issue for that test, **open or closed** (found by its title or a hidden marker, among the issues that `github-actions[bot]` created, because anyone can open an issue in a public repository), and opens one only if there is none. That also recovers a run that opened the issue but no pull request. A closed issue, linked or reused, is not reopened: the pull request says it is closed, for the person to decide. Everything is read before the first issue is opened, so a failed read writes nothing.

GitHub's answer to the pull request may be lost after it opened it. So after any failure but the refusal by the repository setting, the bot looks the pull request up, open or closed, by its exact branch and base. Found is success; not found is reported as not opened; if the lookup fails too, the outcome is reported as unknown, with the branch to inspect.

**For the person.**

- The repository setting "Allow GitHub Actions to create and approve pull requests" must be on. If GitHub refuses the pull request, the run fails and says so. The branch and any issue stay: open the pull request from the branch by hand, or turn the setting on and start a new run, which reuses the issues and makes a new branch. An unused branch blocks nothing and may be deleted. If the results have aged out by then, an issue stays open with no skip: close it.
- The CI of the bot's pull request waits for approval: GitHub creates the workflow runs of a pull request that a workflow's own token opened, but someone with write access must select **Approve workflows to run** on it ([GitHub's documentation](https://docs.github.com/en/actions/concepts/security/github_token)).
- Closing a bot pull request without merging changes nothing in the file, so the bot may propose the same again while 3 runs are still in the window.

Both jobs run only on the default branch and keep no git credential, restore no cache and use no repository secret. In each, only the step that runs the bot is given the workflow's token; `checkout` fetches with it and keeps nothing, and `setup-uv` is told to take none.

## 8. Folder layout

`(later)` marks what a later pull request adds.

```
tests/
  conftest.py               # fixtures: the composition root (no browser)
  quarantine.yaml           # flaky and skipped tests; changed only by a merged pull request
  client/                   # the one HTTP client (ADR 0028): imports no other test package
    transport.py            # HttpTransport; ApiError
    client.py               # SkyhaulApi, ApiSessions
    domains/                # one class per API domain
    models.py               # typed responses
    actor.py                # Actor: an account and its api, in one test
    redaction.py            # Secret, Redactor
    framework_log.py        # FrameworkLog: the redacted log
  infra/                    # the E2E core: never imports Playwright or tests/e2e/ui
    settings.py             # Settings dataclass from env
    timeouts.py             # every timeout, and the multiplier
    waiting.py              # Waiter
    skyhaul.py              # the facade, with no browser
    actors.py               # ActorFactory, SharedActors, the accounts of one test
    visitor.py              # Visitors: API visitors; every visitor's simulation stopped at teardown
    workspace.py            # StaffWorkspace: the test's namespace and drones, opened on first use
    namespace.py            # namespaces per test and per class, cleanup
    plugins.py              # wires the pytest plugins
    db/                     # PostgresDb, RedisDb (named queries, injected)
    sim/                    # SimulatorControl
    drones/                 # DroneFactory, DroneReserve; FakeDrone, its scripted replies, DroneRadio,
                            # BrokerChannel, FakeFleet (the radio of one namespace)
    artifacts/              # Allure writer; trace scrubber, leak check, publishing
    policy/                 # quarantine, selection, retries and the canary, flaky results
    utils/                  # one module per topic, only what is used (json_files)
    events/                 # Mailbox (blocking buffer), Socket.IO EventListener, Events
    flows/                  # (later) multi-step UI journeys built from page objects
  e2e/
    api/                    # API end-to-end tests: the core only, no browser
    ui/                     # browser tests
      conftest.py           #   the browser fixtures, and a skyhaul with a browser
      infra/                #   the browser layer: builds on tests/infra, never on a suite
        facade.py           #     UiSkyhaul: Skyhaul with a browser
        actor.py            #     UiActor: an Actor with its tab
        visitor.py          #     Visitor and UiVisitors: the anonymous visitor in a browser
        fixtures.py         #     browser_host, sessions, browser_scope, the skyhaul fixture
        browser.py          #     BrowserHost: one lazy browser per worker
        sessions.py         #     contexts: sign-in, tabs, one per shared role
        scope.py            #     the tabs of one test
        session_secrets.py  #     credentials received, passwords typed
        visitor_access.py   #     the access token a visitor's browser was given, for its API client
        network.py          #     nothing leaves the web origin
        browser_artifacts.py  #    the recordings of one test's tabs; browser_log.py, its log
        actor_ui.py         #     the app in one tab: its pages
        pages/ panels/ widgets/
  canary/                   # fails on purpose; runs only when asked for (with the browser fixtures)
  infra_tests/              # unit tests of the test infrastructure itself (fakes, no stack)
tools/e2e_stack.py          # the isolated E2E stack
tools/upload_gate.py        # the gate before every upload
tools/allure_report.py      # the pinned Allure tool and the report
tools/flaky_quarantine.py   # is anything quarantined as flaky?
tools/quarantine_bot/       # the weekly bot that proposes quarantine changes
tools/safe_output.py        # checked printing into the public job log
deploy/web/                 # the web UI's image for the E2E stack
```

`make e2e-up` starts the isolated stack with the simulator and the web UI, and `make e2e-setup` installs the Chromium that the locked Playwright expects. `make e2e` checks that the stack is ready, passes its settings to pytest and runs `tests/e2e/api` and `tests/e2e/ui` on 4 workers. The suite stays out of `make test` (the pytest `testpaths` do not include `tests/`), and its dependencies live in the separate `e2e` uv group. `make test-infra` runs `tests/infra_tests`: no stack, no browser and about twenty seconds, so `make check` includes it, and `make typecheck` checks `tests/` and `tools/` with mypy strict. The unit CI job runs both (gitleaks is needed for the gate's tests).

Coverage gates (source only, nothing sent to an outside service): the Python job fails a package below its floor in `scripts/coverage_floors.toml` (`scripts/check_coverage.py`, which also fails on a package with a floor and no data, or data and no floor); the last integration job does the same for the unit and integration tests together, with the `[merged]` floors; the web job runs both Vitest projects with `--coverage` and their thresholds. `make test` and `make web-components` run the same, so `make check` matches CI. Floors only rise; the ratchet policy is in the floors file.

## 9. Build plan

Small pull requests, each green on its own. They keep their numbers; the browser (PR 4) was moved ahead of the fake drone (PR 3), so the rows are in the order they were built.

| PR | Contents | Proof |
|---|---|---|
| 1 | This note, ADR 0021, configurable auth limits, E2E compose override, `make e2e`, `e2e` dependency group, empty `tests/` skeleton | API integration tests still prove today's limits; a unit test proves a configured value is used |
| 2 | Settings, `HttpTransport`, API clients, fixtures, artifact hooks, framework unit tests | API smoke: register a drone, send a command |
| 4 | The web UI in the E2E stack, browser lifecycle, actors' `ui`, pages, panels and widgets, browser artifacts with scrubbing | UI against the real simulator: session, the live fleet, commands acked, an alert raised, acknowledged and removed, a mission launched and one aborted; canary tests for every artifact |
| 3 | `FakeDrone` and `EventListener` | Command ACK, NACK and timeout seen on the socket |
| 5 | Real-simulator set | 5a (done): sandboxes on in the E2E stack, the visitor actor and the visitor lifecycle test. 5b (done): two visitors see only their own fleet, and live updates reach the page after a restart. Then one journey per remaining fault |
| 6a | E2E in CI: the workflow, Allure report and history, service logs, the upload gate, the canary | The canary leaves a trace, video and filtered logs that pass the gate |
| 6b | The weekly quarantine bot, which reads the results artifacts | Its own pull request |
| 7 | [Deployed HTTP probes from #19](e2e-plans/operations.md) (done) | Public API liveness, proxied JSON 404 with response request ID, and the deployed JSON body limit, through `skyhaul.edge`. Two service-integration assertions from the same plan (the mission that stays ACTIVE in an outage, the first acknowledgement's audit row) are in the same PR |

Issues #100 to #103 from the earlier plan are replaced by these.
