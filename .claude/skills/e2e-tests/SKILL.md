---
name: e2e-tests
description: How to write Skyhaul's end-to-end tests, the API-layer tests that share their client, and the framework under them. Use whenever you write, change or review anything in tests/ - an API or UI E2E test or suite, an API-layer test under services/*/tests/api (or a new HTTP-only test in services/api/tests/integration), a page, panel, widget, row or Locators class, a fixture, an API domain client, a named database query, or other tests/infra code - and when you run or debug the E2E suite.
---

# End-to-end tests

The single source for how E2E tests are written here, and for the API client that the API layer (`services/*/tests/api/`) shares with them. Whether a check belongs at a layer at all is the `choosing-tests` skill; the target design is `docs/architecture/test-architecture.md`. Why the framework is built this way: `docs/architecture/m4-e2e.md` and ADR 0021.

## The five rules

1. **Locators live in locators classes.** Every page, panel, widget and row has its own `...Locators` class, defined above it in the same file and held by composition (`self.locators = AlertsPanelLocators(root)`). A locators class holds only locators: properties or methods that return `Locator`, row locators included. The page, panel, widget or row holds only actions, flows and accessors for child objects. Tests assert on `x.locators.y` with `expect`. No locator is built anywhere else.
2. **A panel gets a root `Locator`, never the `Page`**, and never reaches it through `root.page`. A widget that lies over the page (a modal dialog) is created by the page and injected into the panel that opens it.
3. **At least two tests per class, and one class per UI file.** Every test is in a `Test...` class under `tests/e2e/ui` and `tests/e2e/api`, with no base class. A file under `tests/e2e/ui` holds one such class; an API file may hold several. Helper types its fixtures return (a `NamedTuple`) may sit beside it; one that several files need moves to the framework or becomes a fixture. E2E tests are expensive, so a new test joins the suite of its feature rather than starting one of its own. `make test-infra` enforces both; the few suites allowed one test are listed there with their reason.
4. **A suite shares its expensive setup** through class-scoped fixtures. A suite's setup is expensive, so group related tests that share it; Each test passes alone and in any order. Tests are never chained.
   **No `try`/`except`/`finally` in a test body.** Anything that must be undone after the test (a fault injected, a setting changed, a drone started) goes in a fixture that `yield`s, so it is cleaned up when the test fails too and the test reads as what it proves. An expected error is `pytest.raises`. `make test-infra` enforces it for every test in the repository, at every layer, nested functions included: a thread worker that catches exceptions is a module-level helper.
   **A test is one behaviour, and short.** A long journey that fails at its first step loses all the coverage after it. Split it into several tests of the same class, each with its own check. What a test needs before its own step (a page open, a patrol running, a mission launched) comes from a **fixture**, not from the test before it. A test that changes what the fixture made takes a function-scoped fixture of its own; one that only observes can share a class-scoped one. The test that proves the setup step itself does not use the fixture for it, or a broken start would show as an error in the others and not as a failure of its own.
5. **E2E is for happy paths and critical flows only.** No component-level checks.

`make test-infra` enforces rules 1 to 3 (`test_locator_boundaries.py`, `test_test_code_boundaries.py`), including an action taken straight on a row locator instead of through its row object. Grouping, independence and rule 5 are for the author and the reviewer.

## What belongs here

| Check | Layer |
|---|---|
| Staff sign in through the form and reach the live fleet | UI E2E |
| A go-to sent from the form is ACKED in the log and flies the drone there | UI E2E |
| A removed alert disappears from a colleague's open page without a reload | UI E2E |
| A mission planned on the page becomes ACTIVE | UI E2E |
| A mission is flown to COMPLETED; an aborted one brings the drone home or to a new point | API E2E (`tests/e2e/api/test_missions.py`) |
| A mission aborted from the page reaches the drone and is shown ABORTED | UI E2E, fake drone |
| A visitor's simulation starts by itself, is restarted and stopped | UI E2E |
| A visitor's injected fault refuses the next command; one visitor's restart leaves another alone | API E2E (`tests/e2e/api/test_visitors.py`) |
| A signed-out session is refused by the server, and only that session | API E2E (`tests/e2e/api/test_sessions.py`) |
| A signed-out browser is not restored by a new page load | UI E2E |
| A sent command is stored and audited under its request id | API E2E |
| A viewer is offered no Acknowledge button | component (`AlertList.test.ts`) |
| Send is disabled while the drone is certain to refuse | component (`CommandForm.test.ts`) |
| A waypoint out of range shows why Save is disabled | component (`MissionPlanner.test.ts`) |
| "Acknowledged by you at ..." is worded and formatted this way | component (`AlertList.test.ts`) |
| The server answers a viewer's action with 403 | API layer (the permission matrix, see `choosing-tests`) |

So no E2E assertion on enabled or disabled controls, controls hidden per role, labels, validation messages or formatting. Asserting that a value arrived (`ACKED`, `ACTIVE`, an email) is the outcome of a flow, not a formatting check. The API suite stays smoke-level: that the deployed services are wired together, not every rule of an endpoint. Every rule of an endpoint belongs to the API layer. No E2E test or `tests/infra` module imports a service package (`skyhaul_api`, `skyhaul_ingestor`, `skyhaul_drone_sim`, `skyhaul_copilot`): the framework may use `skyhaul_contracts` and the key, namespace and live-state helpers of `skyhaul_fleet_core`, nothing else.

## A suite, annotated

```python
"""Missions, flown by the real simulator."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect  # the only name a test takes from Playwright

from tests.client.models import GeoPoint, MissionState
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.e2e.ui.infra.facade import UiSkyhaul  # a UI test; an API test takes Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that the mission is still flying while
the test looks at it."""


@pytest.mark.real_sim  # it flies simulated drones
class TestMissions:  # no base class
    # Expensive setup, once per class: drones launched together. Each test takes its own.
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    def test_mission_planned_on_the_page_and_launched_becomes_active(
        self, skyhaul: UiSkyhaul, reserve: DroneReserve
    ) -> None:
        # Arrange: data through the API and the simulator, never by driving the UI.
        courier = reserve.take()
        target = GeoPoint(lat=round(courier.home.lat + NORTH_DEGREES, 6), lon=courier.home.lon)
        dispatcher = skyhaul.dispatcher  # act as the role whose journey this is
        fleet_page = dispatcher.ui.fleet.open()  # returns signed in and live
        fleet_page.fleet_list.row(courier.id).select()
        fleet_page.show_missions()

        # Act: the actions of page objects.
        fleet_page.missions.planner.enter_route([target])
        fleet_page.missions.planner.save_and_launch()

        # Assert in the UI: `expect` on a locators member. It waits.
        detail = fleet_page.missions.detail
        expect(detail.state.locators.text).to_have_text("ACTIVE")
        expect(detail.locators.progress).to_have_text("0%")
        # Assert on the server: a page that only looks right cannot pass.
        (mission,) = dispatcher.api.missions.list(drone_id=courier.id).data.items
        assert (mission.state, mission.created_by) == (MissionState.ACTIVE, dispatcher.user.id)
        assert [(w.lat, w.lon) for w in mission.waypoints] == [(target.lat, target.lon)]

    def test_second_behaviour_of_the_same_suite(
        self, skyhaul: UiSkyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()  # another drone: nothing the first test did can show here
        ...
```

The real suites are in `tests/e2e/ui/test_missions.py`.

## Fake drone or real simulator

**Take a fake drone unless the behaviour under test is the drone's own.** Everything behind the broker is real either way; a fake is ready in under a second and says exactly what the test needs.

| The test needs | Use |
|---|---|
| An alert, a battery level, a position, a flight state | `skyhaul.drones.fake()` |
| A command to be ACKed, NACKed, never answered, or to know what reached the drone | a fake with `on_command`, `wait_for_command` |
| A mission to reach the drone and be reported | a fake: `report_mission` |
| Real movement, a mission flown or aborted, the drone arming itself, an injected fault | `skyhaul.drones.launch()` or a reserve, in a test or class marked `@pytest.mark.real_sim` |

The `real_sim` set stays small: live movement, one command journey, one fault, mission completion, return home, a visitor's simulation. `make e2e ARGS="-m real_sim"` runs it; `-m "not real_sim"` the rest. A suite mixing fake and simulated drones marks only its simulated tests. `make test-infra` refuses an unmarked test that calls `launch`, `reserve`, `take_off` or `lose_link`, directly or through its suite's fixtures, autouse fixtures, `usefixtures` or `self.` helpers.

```python
class TestCommands:
    def test_command_the_drone_refuses_is_pushed_to_its_sender_as_nacked_with_the_reason(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()  # registered, landed, on until the test ends
        courier.on_command("ARM", reply=Nack("INVALID_STATE"))  # script, then act
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)  # before the action it waits for

        sent = dispatcher.api.drones.send(courier.id, "ARM").data

        pushed = events.wait_for_command_end(sent)
        assert (pushed.status, pushed.nack_reason) == (CommandStatus.NACKED, "INVALID_STATE")
        stored = dispatcher.api.commands.get(sent.id).data
        assert (stored.status, stored.nack_reason) == (CommandStatus.NACKED, "INVALID_STATE")
```

| A fake drone | |
|---|---|
| Does | `set_battery`, `set_flight_state`, `fly_to`, `raise_alert`, `report_mission` |
| Answers | `on_command(type, reply=...)` with `Ack()` (default), `Nack(reason)`, `NoReply()`; `delay_s` on the first two |
| Hears | `wait_for_command(type)`: the contract-valid payload and correlation id that arrived |

- **An ACK changes nothing.** After an ACKed ARM the drone is armed only if the test says `set_flight_state("ARMED")`. A test that must prove the drone does something is `real_sim`.
- A method returns when the broker has the message, not when the system has used it: wait with `expect`, a listener or the `Waiter`.
- A page's alert row needs the alert's id: `skyhaul.drones.raise_alert(fake, code)` returns it.
- A fake's scripted answers are the drone's own behaviour. Nothing else is set up through the broker: the fakes' broker user cannot send a command or reach another service's queue, and the real simulator's faults go through its control API.
- Do not give a class-shared fake a script or a new state in a test: it is suite data. Make your own; it costs under a second.

## Live events

For what is pushed and has no UI, mostly in API tests. In a UI test, `expect` the page instead.

```python
events = skyhaul.events.listen(skyhaul.dispatcher, courier)  # first: then act
sent = skyhaul.dispatcher.api.drones.send(courier.id, "ARM").data

assert events.wait_for_command_end(sent).status is CommandStatus.ACKED
```

- Open the listener **before** the action. It is connected when `listen` returns, and keeps what arrives before the wait.
- It hears what that actor's role is sent, about the drones you name and no others.
- `wait_for(name, drone_id, where, description=...)` for any other event. Waits consume nothing.
- A disconnect or an overflow fails the waits, and the test at teardown. Never catch it.

## Do and don't

```python
# Do: assert on a locators member, which waits.
expect(row.locators.acknowledged_note).to_be_visible()

# Don't: build a locator in a test.
expect(page_root.get_by_test_id(f"alert-acked-{alert.id}")).to_be_visible()

# Don't: read once and assert, which does not wait.
assert row.locators.acknowledged_note.is_visible()
```

```python
# Do: address a row by the id the API gave you.
row = alerts.row(alert.id)

# Don't: reach the page from a panel to build a `has=` filter.
row = rows.filter(has=root.page.get_by_text("LINK_LOST"))
```

No `has=` filter is needed today, because rows are addressed by id. Playwright evaluates a `has=` inner locator inside each row, so one chained from the panel's root matches nothing; do not get round that with `root.page`. If a row has no id to go by, filter it in the locators class with `has_text` on stable text, or ask the frontend agent for a `data-testid` that holds the id.

```python
# Do: count and remove only after filtering to your own drone.
alerts.filter_by_drone(courier.id)
expect(alerts.locators.total).to_have_text("1")

# Don't: a global count, or clearing what other tests own.
expect(alerts.locators.total).to_have_text("0")
```

```python
# Do: check absence after the thing it would sit on is shown.
expect(colleague_alerts.row(alert.id).locators.root).to_be_visible()
alerts.remove_filtered()
expect(colleague_alerts.locators.rows).to_have_count(0)
```

## Naming

| What | Rule | Example |
|---|---|---|
| Test file | `test_<feature>.py` in `tests/e2e/ui` or `tests/e2e/api` | `e2e/ui/test_missions.py` |
| Suite | `Test<Feature>` | `TestAlerts`, `TestStaffSession` |
| Test | the behaviour as a sentence, traceable to the acceptance criterion it proves: who or what, the action, the outcome | `test_active_mission_aborted_with_return_home_ends_aborted` |
| Fixture | a noun, never `get_x` or `create_x` | `reserve`, `clerk`, `sent` |
| Panel, widget, row | `<Thing>Panel` or the app component's name; `<Thing>Row` | `AlertsPanel`, `ConfirmDialog`, `AlertRow` |
| Locators class | the class's name plus `Locators` | `AlertRowLocators` |
| Locator member | what it is; a control ends in its kind | `total`, `send_button`, `row(alert_id)` |
| Action | a verb | `select()`, `save_and_launch()` |

## Fixtures

Tests and suites ask only for these. Everything else in `tests/conftest.py` is wiring, and `make test-infra` refuses it, as it refuses building a framework class (plain data such as `GeoPoint` and `Waypoint` is fine).

| Fixture | Scope | For |
|---|---|---|
| `skyhaul` | test | The facade: actors, `api`, `as_user(account)`, `new_api_visitor()`, `drones`, `events`, `missions`, `sessions`, `edge` (fixed probes of the deployed HTTP edge), `sim`, `db`, `waiter`. `drones` and `sim` open the test's namespace on their first use. Annotate it `Skyhaul` in `tests/e2e/api`. In `tests/e2e/ui` it is a `UiSkyhaul` (`tests/e2e/ui/infra/facade.py`): annotate it so, and it adds `ui`, `signed_out_ui()`, `new_visitor()` and a `ui` on every actor |
| `skyhaul_api` | session (per worker) | The admin's `SkyhaulApi`, for class and module setup |
| `skyhaul_db` | session (per worker) | `postgres` and `redis` named queries, for class and module setup or a test that needs only them |
| `suite_drones` | class | A `DroneFactory` in the class's own namespace: `register()`, `fake()`, `launch()`, `reserve(n)` |
| `suite_actors` | class | Users the class owns: `suite_actors.new(role)`, retired with the class |
| `suite_namespace` | class | The namespace behind `suite_drones`. Ask for it only to create something else in it |

Suite fixtures of your own are class-scoped and written like this. Anything made outside the suite namespace is removed after a `yield`.

```python
class TestStaffSession:
    @pytest.fixture(scope="class")
    @classmethod
    def clerk(cls, suite_actors: Actors) -> Account:
        return suite_actors.new(StaffRole.DISPATCHER)
```

- **Steps of one journey** are separate tests that start from a fixture. A fixture that opens the page and waits for a state is function-scoped (`@pytest.fixture` in the class, asking for `skyhaul`), and returns what the test needs, for example a `NamedTuple`. See `tests/e2e/ui/test_visitor_simulation.py`.
- A rerun (`E2E_RETRIES=1`) does **not** set the class up again. So a test must find its suite data as the first attempt did.
- A class that uses `suite_namespace` (also through `suite_drones`) or `suite_actors` stays on one xdist worker (`--dist loadgroup`).

## Actors and data isolation

- **Suite data is read-only for tests.** Shared setup is for what tests only observe (a registered drone, a user, a command already sent) or an expensive prerequisite handed out one per test. A test that changes a drone takes its own: `reserve.take()`, or `skyhaul.drones.launch()` when the launch itself is under test.
- Observe only what does not change by itself. A command nobody answers turns `TIMED_OUT` while the class runs.
- A reserve drone lives in the suite's namespace: cut its link with `reserve.lose_link(drone)`. For a drone of the test's own namespace use `skyhaul.drones.lose_link(drone)`.
- Other tests' drones, alerts and missions are on the same page. Find yours by id and filter to your drone before you count or remove. No global counts, no clearing.
- `skyhaul` starts as the admin (`skyhaul.api`, `skyhaul.ui`). `skyhaul.dispatcher` and `skyhaul.viewer` are **shared by the worker: never sign them out or change their users**.
- To end or change a session, use your own: `skyhaul.new_actor(role)` (a new user, retired with the test) or `skyhaul.as_user(account)` (a session of your own on a suite user).
- **A password is typed only in `skyhaul.signed_out_ui()`**, which records nothing.

### A visitor of the public demo

`skyhaul.new_visitor()` is an anonymous visitor: a browser context of its own for every call (never shared, never reused by a rerun), no password and no session yet. **Opening `/` makes the app start the session by itself** and, with it, a five-drone patrol. `visitor.api` is that same session (the framework takes the access token the browser was given: no second login and no copied refresh cookie), `visitor.ui` is its tab, `visitor.user` the user the server made.

```python
from tests.client.models import SandboxState

visitor = skyhaul.new_visitor()
fleet_page = visitor.ui.fleet.open()  # the app starts the session and the simulation
expect(fleet_page.simulation.locators.state).to_have_text("Running")
first = visitor.wait_for_simulation(SandboxState.RUNNING)  # the server names the namespace
# Its start commands are taken once the patrol is ACTIVE: a fault is safe from then on.
visitor.wait_until_patrolling(first.drone_ids[0])
```

- **A visitor has no simulator or control handle**, and nothing in a test or the framework creates, resets or names an `sb` namespace: the server's sandbox manager allocates them and `visitor.api.sandbox.current()` reports them. `make test-infra` fails on a visitor that gains a simulator or namespace import, and on an `sb...` namespace written in `tests/`. Faults are the three fixed buttons of the page.
- A visitor's test that never asks for `skyhaul.drones` or `skyhaul.sim` opens no staff namespace.
- The simulation is stopped at teardown through the visitor's own API (`DELETE /sandbox`), also after a failure, before its context closes. A test that stops it itself is fine: the call is idempotent.
- **The visitor's context records nothing** (no trace, video or screenshot): its access, refresh and CSRF secrets are issued in the browser, where no scrubber has been shown to remove them. A failure keeps the redacted browser log and service log lines. Never type or read a visitor's token or cookie; do not call `keep_session()` on its tab.
- Wait on state, never on idleness: no sleeps, never through the 10-minute idle expiry, and polling the visitor's API is no proof of inactivity (it counts as activity, issue #123). Starting, patrolling and stopping take real time: the visitor's waits allow `slow_operation`.
- After a stop, prove the **rows** are gone with `skyhaul.db.postgres.namespace_rows(ns)` and `.sandbox(ns)`, only after they showed that data existed and the simulation reached STOPPED. The live state is gone too: `skyhaul.db.redis.sandbox_keys(ns).drone_state` is empty once the simulation reached STOPPED, or once a restart's new run is there, because telemetry still queued brings no key back (issue #149).
- **A stranger at `/` is a visitor in this stack.** To see the login form, open `/login` (`ui.login.visit()`).
- Set failures up through the simulator (`lose_link`) or as a fake drone's own behaviour (`on_command`), never by publishing into the message broker yourself. Writing to the databases is allowed only through a named write method of the E2E database clients (`tests/infra/db`, ADR 0028; none exists until a case needs one), for state no endpoint or fake drone can create or that costs real minutes to reach: an insert into the real Postgres, or an insert or removal of a Redis key. Each method states why it exists; a test never writes SQL or a raw Redis command; a Redis method touches only a key no running service writes for that test (a namespace is not enough: the ingestor writes `drone:<id>` for any drone of it, issue #149); the write connection is separate, loopback-only, and never points at a deployed environment. Checking data stays with `skyhaul.db.postgres` and `skyhaul.db.redis`.

## Waiting

| Waiting for | Use |
|---|---|
| UI state | `expect(...)`, used directly |
| REST, Postgres, Redis or simulator state | `skyhaul.waiter.wait_until(probe, condition, description=...)` |
| A flight: a mission reaching a state, a drone far from home or landed on it | `skyhaul.missions.wait_for(id, state)`, `skyhaul.drones.wait_until_away_from_home(drone, metres)`, `wait_until_landed_at_home(drone)`. They allow `slow_operation`, because the simulator flies in real time. Keep routes short and low |
| Screen geometry that `expect` cannot say | A page object method that measures, polled with `skyhaul.waiter` |
| Anything else a flight has to bring about, such as a marker moving on the map | `skyhaul.drones.wait_for_flight(probe, condition, description=...)`: a flight takes real time, so never the plain `Waiter` limit |
| A pushed event with no UI | `skyhaul.events.listen(actor, drone)` (in the API layer `skyhaul.listen(actor, drone_id)`), then `wait_for_command_end` or `wait_for`. It blocks until notified. To show an event came once or never, cause a later one, `wait_for` it, then count with `arrived` |
| A command reaching a fake drone | `fake.wait_for_command(type)`. It blocks until notified |

```python
answered = skyhaul.waiter.wait_until(
    lambda: skyhaul.api.commands.get(sent.id).data,
    lambda command: command.status in FINAL_COMMAND_STATUSES,
    description=f"the drone's reply to ARM {sent.id}",
)
```

- No `sleep`, `wait_for_timeout` or `networkidle`.
- No timeout numbers in tests or page objects. Every one is a field of `Timeouts` (`tests/infra/timeouts.py`). A flake is fixed by waiting for the right thing, not by waiting longer or retrying.
- Wait on the server for what takes a flight, then `expect` it on the page.
- A command nobody answers is `TIMED_OUT` after 3 s on the E2E stack (the overlay's setting, not the product's 10 s). Do not rely on a longer silence.
- Inside the framework, what another thread delivers goes through a `Mailbox` (`events/mailbox.py`); never poll for it.
- Two events with no guaranteed order need two waits. A mission's final status can arrive before the reply to the abort command.
- `page.open()` returns once the page is ready (for the fleet: signed in, socket live).

## Locator priority

1. Role and accessible name, or label (`get_by_role`, `get_by_label`).
2. `data-testid`, where the text is not stable: ids in names, units in labels, counts, values.
3. A data attribute where there is nothing else. The map is a canvas: a drone is its label's `data-testid`, with `data-lat` and `data-lon`.

**A data attribute proves the data arrived, not that anything was drawn from it.** The label gets `data-lat` even if the marker never moves. To prove movement, measure on screen against something that stands still (`FleetMapPanel.pixels_north_of_home`): a position on the screen alone also changes when the map pans or zooms.

Never CSS classes, tags, structure or XPath. A hook that is missing is the frontend agent's to add; do not change `web/` from a test task.

## The API client and the API layer

`tests/client` is the one client for every test that sends a request: the API layer (`services/*/tests/api/`) and both E2E suites (ADR 0028). It imports nothing from `tests/infra`, `tests/e2e/ui`, Playwright or a service. The API layer builds its own `skyhaul` fixture in `services/<svc>/tests/api/conftest.py` (served app on `127.0.0.1:0`, actors, its database access, the `broker` listener that reads the commands the app publishes, `skyhaul.listen(actor, drone_id)` for what the app pushes on Socket.IO, and `skyhaul_on(config)` for an app with its own config) and never imports `tests/infra`; E2E points the same client at the stack through its own `skyhaul`. The tests read the same way in both.

1. **No endpoint is written in a test.** A test calls domain methods (`dispatcher.api.missions.create(...)`) and never holds a path, a URL or an HTTP verb. The only path literals outside the route table are the probes in `tests/client/edge.py` (an unknown route, a trailing slash, an oversized body).
2. **One domain method per route.** It returns an `ApiResponse` (rule 3): `return self._call(GET_COMMAND, Command, command_id=command_id)`. Routes and Socket.IO event names are generated from the OpenAPI spec (`operationId`, `x-socketio`) by `make contracts`; a domain method uses the route constant, never a string (`test_routes.py` fails on a path literal, a wrong keyword or a wrong verb). A new endpoint gets its method in the same PR.
3. **A call returns an `ApiResponse`** (`tests/client/response.py`): `status_code`, `headers`, `error`, `detail`, `fields`, and `data`, the validated model of a success. A test of a refusal asserts them one per line: `assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY`, `assert response.error == "validation_failed"`. A status is written with `http.HTTPStatus`, never as a number. A refusal does not raise, so setup reads `.data` (which fails on a refusal) or asserts the status; `test_responses_are_read.py` fails on a dropped response. A 5xx other than a documented 503 raises `ServerError`, so a rerun cannot hide it. Headers are parameters with a name (`idempotency_key=`), and a method that must send an invalid body takes `body=`. In the API layer the caller is a fixture (`admin`, `dispatcher`, `viewer`, `anonymous`); use `skyhaul.actor(role)` for a test parametrized by role or one that needs the user's id. **Being converted:** every domain works this way except copilot and the simulator. Those two still return the model and raise `ApiError` (`with refused(HTTPStatus.FORBIDDEN, "forbidden"):`) until their PR; write new methods the new way.
4. **Auth goes through the API.** Staff sign in with `/auth/login`, a visitor starts with `/auth/visitor`. No test mints a token or imports `skyhaul_api.auth`.
5. **The API layer's limits.** From a service package a test file imports only `create_app`, `Config` and the models as data (`test_layers.py` enforces it); the `skyhaul` fixtures in `conftest.py` also take what starts and stops the app (the lifecycle keys, `stop_realtime`, `stop_sandboxes`), the fakes of the seams (`seam_fakes`: the simulator's control API for `sandbox_control`, a scripted publisher for `publisher`, in `skyhaul_on_script`), the `FakeClock` of the `clock` seam (`skyhaul_with_clock`) and `hash_password` for the users it seeds. A fault is a product seam: a `create_app` argument (`publisher`, `sandbox_control`) or a `Config` value; if the seam is missing, the PR adds it to the product. No `monkeypatch` of production code, no Flask test client, no `app.extensions`. It runs no other Skyhaul service: the command it publishes is read with the `broker` listener, and drone replies are the ingestor's integration tests and E2E's business.
6. **Expected answers come from the test or from a contract.** The permission matrix reads each route's `x-permission` and the roles' `x-role-permissions` from the checked-in OpenAPI spec, never `has_permission`.
7. **Every answer and live event the client gets is checked against the OpenAPI contract** by the client itself (`tests/client/contract.py`), so a test writes nothing for it. What the browser requests in a UI test is not: those operations are covered in the API layer. A missing, renamed or extra field, an undocumented status or an unknown event raises `ContractError`, which is never retried. Fix the product or the contract, never the check. An event a test publishes in the ingestor's place must be a whole contract payload.
8. **Isolation is the E2E isolation** (ADR 0004): a namespace and new users per test, containers once per session, safe under xdist.

## Templates

Each is real code from `tests/infra` (the core) or `tests/e2e/ui/infra` (the browser layer). Copy the shape, and add only what a test uses.

**Where framework code goes.** Anything that touches Playwright (a page, panel, widget, browser fixture, browser artifact) goes in `tests/e2e/ui/infra`. The HTTP client, its models and its redaction helpers go in `tests/client`, which imports no other test package. Everything else goes in `tests/infra`, which never imports Playwright or `tests.e2e.ui`, so no browser code reaches an API test, and which the API layer never imports. `tests/e2e/ui/infra` builds on `tests/infra` and never on a suite. `make test-infra` checks the imports (`tests/infra_tests/test_layers.py`).

### Locators class and panel

```python
from __future__ import annotations

import re

from playwright.sync_api import Locator


class UserMenuLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def identity(self) -> Locator:
        """The signed-in user's email, in the account menu: open it first."""
        return self._root.get_by_test_id("user-menu-email")

    @property
    def menu_button(self) -> Locator:
        return self._root.get_by_role("button", name=re.compile(r"^Account menu for "))

    @property
    def sign_out_item(self) -> Locator:
        return self._root.get_by_role("menuitem", name="Sign out", exact=True)


class UserMenu:
    """Who is signed in, and the way out. ``root`` is the page's top bar."""

    def __init__(self, root: Locator) -> None:
        self.locators = UserMenuLocators(root)

    def open(self) -> None:
        """Open the account menu if it is not open: the avatar toggles it."""
        if self.locators.menu_button.get_attribute("aria-expanded") != "true":
            self.locators.menu_button.click()

    def sign_out(self) -> None:
        self.open()
        self.locators.sign_out_item.click()
```

### Widget

```python
from __future__ import annotations

from playwright.sync_api import Locator


class ConfirmDialogLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def button(self, label: str) -> Locator:
        return self._root.get_by_role("button", name=label, exact=True)


class ConfirmDialog:
    """The app's modal question (``ConfirmDialog``). A modal lies over the whole page, so the
    page creates it and hands it to the panel that opens it."""

    def __init__(self, root: Locator) -> None:
        self.locators = ConfirmDialogLocators(root)

    def confirm(self, label: str) -> None:
        """Waits until the button is enabled: the app disables it while it counts."""
        self.locators.button(label).click()
```

A widget inside a panel (`Select`, `Chip`) is created by the panel from the panel's own locators: `Select(self.locators.drone_filter).choose(drone_id)`.

### Row object

The panel's locators class has the row locator; the panel has the accessor.

```python
from __future__ import annotations

from playwright.sync_api import Locator


class FleetRowLocators:
    def __init__(self, root: Locator, drone_id: str) -> None:
        self._root = root
        self._id = drone_id

    @property
    def root(self) -> Locator:
        return self._root

    @property
    def flight_state(self) -> Locator:
        return self._root.get_by_test_id(f"fleet-row-state-{self._id}")


class FleetRow:
    def __init__(self, root: Locator, drone_id: str) -> None:
        self.locators = FleetRowLocators(root, drone_id)

    def select(self) -> None:
        self.locators.root.click()


class FleetListPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def row(self, drone_id: str) -> Locator:
        return self._root.get_by_test_id(f"fleet-row-{drone_id}")


class FleetListPanel:
    """The list of drones. Other tests' drones are in it too: ask for your own by id."""

    def __init__(self, root: Locator) -> None:
        self.locators = FleetListPanelLocators(root)

    def row(self, drone_id: str) -> FleetRow:
        return FleetRow(self.locators.row(drone_id), drone_id)
```

### Page

Only a page sees the `Page`. It builds its panels from its locators, and the dialogs they need. A new page is also added to `ActorUi` (`tests/e2e/ui/infra/actor_ui.py`). The whole of `tests/e2e/ui/infra/pages/login.py`:

```python
from __future__ import annotations

from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.client.client import Credentials
from tests.e2e.ui.infra.pages.base import BasePage


class PasswordInRecordingError(Exception):
    """A test tried to type a password in a browser that records artifacts."""


class LoginPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def form(self) -> Locator:
        return self._page.get_by_test_id("login-form")

    @property
    def email(self) -> Locator:
        return self.form.get_by_label("Email", exact=True)

    @property
    def password(self) -> Locator:
        return self.form.get_by_label("Password", exact=True)

    @property
    def submit_button(self) -> Locator:
        return self.form.get_by_role("button", name="Sign in", exact=True)


class LoginPage(BasePage):
    path: ClassVar[str] = "/login"

    def __init__(self, page: Page, *, may_type_password: bool) -> None:
        """``may_type_password`` is true only in a browser that records nothing: a trace keeps
        every typed value, and a video shows the typing."""
        super().__init__(page)
        self.locators = LoginPageLocators(page)
        self._may_type_password = may_type_password

    def wait_until_ready(self) -> None:
        self.locators.form.wait_for()

    def sign_in(self, credentials: Credentials) -> None:
        """Fill in the form and submit it. What happens next is for the test to assert."""
        if not self._may_type_password:
            raise PasswordInRecordingError(
                "this browser records artifacts: type passwords only in skyhaul.signed_out_ui()"
            )
        self.locators.email.fill(credentials.email)
        self.locators.password.fill(credentials.password.reveal())
        self.locators.submit_button.click()
```

The injection, from `FleetPage.__init__`:

```python
self.missions = MissionsPanel(
    self.locators.missions, abort_dialog=self._dialog("Abort the mission?")
)
```

### API domain client method

One class per domain in `tests/client/domains/`, added to `SkyhaulApi` in `tests/client/client.py`. Response models are in `tests/client/models.py`, with only the fields tests read. A list is always filtered to the test's own data. A method names a route constant of `tests/client/routes.py` (generated by `make contracts`), never a path: path parameters are keywords (`test_routes.py` checks them), a query goes in `query=`. A list returns the page model (`.data.items`), and a response without a body is `NoContent`.

```python
from tests.client.base import ApiBase
from tests.client.models import Command, CommandPage
from tests.client.response import ApiResponse
from tests.client.routes import LIST_DRONE_COMMANDS, SEND_COMMAND


class DronesApi(ApiBase):
    def send(self, drone_id: str, command_type: str) -> ApiResponse[Command]:
        return self._call(SEND_COMMAND, Command, body={"type": command_type}, drone_id=drone_id)

    def commands(self, drone_id: str) -> ApiResponse[CommandPage]:
        """The drone's commands, newest first."""
        return self._call(LIST_DRONE_COMMANDS, CommandPage, drone_id=drone_id)
```

### Named database query

In `tests/infra/db/postgres_db.py`: a row dataclass, a constant statement and a method of `PostgresDb`. The session is read-only. Tests never write SQL.

```python
@dataclass(frozen=True)
class CommandRow:
    status: str
    correlation_id: str
    requested_by: str


_COMMAND: Final = """
    SELECT status::text, correlation_id::text, requested_by::text FROM commands WHERE id = %s
"""


class PostgresDb:
    def command(self, command_id: str) -> CommandRow | None:
        rows = self._query("command", _COMMAND, command_id)
        return CommandRow(**rows[0]) if rows else None
```

## Proving a session ended

Without a browser, a session is the two cookies it holds: `skyhaul.sessions.start(email, password)` signs in and keeps them, `.end(kept)` signs it out and `.refresh(kept)` asks the server about it (`tests/e2e/api/test_sessions.py`). The rest of this section is the same question put to a browser's own session.

The login form after "Log out" proves only that the browser forgot its cookies. Keep the session's refresh credentials while it works, and ask the server about them afterwards:

```python
signed_out = ui.keep_session()  # after the page is open
ui.fleet.user_menu.sign_out()
expect(ui.login.locators.form).to_be_visible()

refused = skyhaul.sessions.refresh(signed_out)
assert refused.refusal_id is not None
assert skyhaul.db.postgres.refresh_refusal_reason(refused.refusal_id) == "revoked"
```

The server answers every dead session the same way, so the audit log's reason is what shows it was revoked. A CSRF mismatch, a just-rotated token or a rate limit raises instead of counting as refused. Keep a second session of the same user and assert that it is still accepted: that is the control showing the question can be answered yes. A refresh spends the token, so do not load another page in a browser whose kept session was accepted.

## Artifacts and secrets

- A failed test attaches traces, videos, screenshots and logs by itself, all scrubbed. Do not attach your own files or call Playwright's tracing, and do not pass `--tracing`, `--video` or `--screenshot` (refused: they do not scrub).
- Passwords and tokens travel as `Secret`. Reveal one only at the call that sends it, and never print or log it, a header or a cookie.
- The API and ingestor log lines of a failed test are attached too, filtered by the test's correlation ids. A test does nothing for this and never reads a service's log.
- CI uploads only what `tools/upload_gate.py` staged. A new kind of artifact must pass it: give it a check there and a planted-secret test, never an exception. A binary must be approved by `tests/infra/artifacts/publishing.py`.
- Recordings nobody has checked live in the run's private directory (`artifacts/recordings.py`), Playwright's temporary files included. Write nothing unchecked anywhere else.
- What the redactor cannot check is withheld, not published. If you add a new source of artifacts, it goes through `tests/infra/artifacts` with a canary test.
- Never read `.env` files. Settings come from the environment through `Settings` only.
- The broker URL is a `Secret` too, and its user is the fake drones' own, never the broker's admin.

## Quarantine

`tests/quarantine.yaml` (state `flaky` or `skip`, date, reason, links; a `skip` needs an issue). The markers `skyhaul_flaky(reason)` and `skyhaul_skip(reason, issue)` mean the same on a test. The file changes only in a pull request that a person merges. The weekly quarantine bot (`tools/quarantine_bot/`; design note, "The quarantine bot") may add a `flaky` entry or move one from `flaky` to `skip`; nothing else writes it by itself. **Only a person takes a test out of quarantine or relaxes an entry**, after investigating, in a reviewed pull request; an agent never removes or weakens an entry. Keep `entries:` a block list. A pass on a rerun is reported as flaky, never as passed.

**A fix of a flaky test is proven by a stress run**, and so is a request to take a test out of quarantine: `make stress TEST=<path::name>` (20 runs, the default since 2026-12-17) passes every run. Start it on the fix's branch (`gh workflow run stress.yml --ref <branch> -f test=<id>`; without `--ref` it runs `main`) and link a green run of the `Stress test` workflow in the pull request, because a timing flake that passes on a laptop can still fail on a runner. This holds for unit, integration, E2E and web tests. On a pull request, a comment line `Stress: <id>` or `Stress:20 <id>` and then the `stress` label does the same; the labels `run:integration`, `run:component`, `run:api` and `run:e2e` run one test type. A label runs the pull request's own code: read the diff of a fork's pull request first, and check that its newest commit is the one you read.

## Run and debug

```sh
make e2e-setup                    # once: the pinned Chromium
make e2e-up                       # the isolated stack (project skyhaul-e2e); after a web/ or services/ change, again
make e2e                          # 4 workers; WORKERS=N, E2E_RETRIES=1, FRESH=1
make e2e ARGS="-k mission"        # some tests
make e2e HEADED=1 SLOWMO=300 WORKERS=1 ARGS="-k mission"                        # watch
PWDEBUG=1 E2E_TIMEOUT_MULTIPLIER=40 make e2e HEADED=1 WORKERS=1 ARGS="-k mission"  # step through
uv run --group e2e playwright show-trace <trace.zip>
make e2e-flaky                    # the quarantined flaky tests only
make e2e CANARY=1 ARGS="-k canary"  # a failure on purpose: see what one leaves
make e2e-allure-cli e2e-report    # the HTML report of the last run, as CI makes it (needs Java)
make e2e-gate                     # check and stage what CI would upload (needs gitleaks)
make e2e-down                     # stop it; FRESH=1 also deletes its data
make test-infra                   # the framework's own tests: no stack, no browser
```

Never use `make up`, `make down`, `make down-volumes`, `make sim` or `make seed` for E2E work: they act on the developer's own stack. CI (`.github/workflows/e2e.yml`) runs the suite with retries, except after an unexpected 5xx: the API client raises `ServerError`, which is never retried (a server bug is a failure, not a flake); `tests/canary` runs there only when a person switches the workflow's `canary` input on. A failed test's artifacts are in the Allure data and in `e2e-results/artifacts/main/<test>/attempt-N/`.

To show that a suite's tests are independent, run each alone (`ARGS="-k <test name>"`) and check the suite passes.

## Review checklist

- [ ] Each new or changed E2E test has an entry in the [domain test plans](../../../docs/architecture/e2e-plans/README.md) explaining its proof, layer, setup cost and timing risks.
- [ ] No lower layer can prove this, and it is a happy path or a critical flow.
- [ ] In a `Test...` class (no base; the only one of its file under `tests/e2e/ui`), with at least one other test; the name says the behaviour.
- [ ] One behaviour and short: a journey is several tests whose setup comes from fixtures, so an early failure hides nothing after it. The test of a setup step does not use the fixture for it.
- [ ] No `try`, `except` or `finally` in a test: setup and cleanup are a fixture with `yield` (it runs after a failure too), an expected error is `pytest.raises`. `make test-infra` fails on a `try` in any test of the repository.
- [ ] Passes alone and in any order, and on a rerun: it changes only drones, alerts and missions of its own.
- [ ] Set up through the API and the simulator; the outcome checked in the UI **and** on the server.
- [ ] Locators only in `...Locators` classes; panels get a root; dialogs injected by the page.
- [ ] `expect` or `wait_until`; no sleeps, no new timeout numbers, no added retries.
- [ ] No global counts; shared actors untouched; passwords only in `signed_out_ui()`; a visitor has no simulator handle and no test names an `sb` namespace.
- [ ] A fake drone unless the drone's own behaviour is under test; every test with a simulated drone is `real_sim`.
- [ ] Only members that a test uses were added.
- [ ] No path, URL or HTTP verb in a test: it calls domain methods; a new endpoint has its domain method.
- [ ] Auth through the API; no minted token; no service package imported.
- [ ] The test can fail: it would not pass if the feature were removed.
- [ ] `make test-infra`, `make typecheck`, `make lint` and `make e2e` pass.
