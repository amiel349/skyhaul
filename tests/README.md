# End-to-end tests

pytest and Playwright against a running stack: API tests in `api/`, browser tests in `ui/`. Design: [`docs/architecture/m4-e2e.md`](../docs/architecture/m4-e2e.md), decisions: [ADR 0021](../docs/adr/0021-e2e-framework.md).

```sh
make e2e-setup           # once, and after a Playwright update: install the pinned Chromium
make e2e-up              # start the isolated E2E stack; safe beside `make up`
make e2e                 # the suite on 4 workers (WORKERS=N to change)
make e2e E2E_RETRIES=1   # up to 3 attempts per test, as CI will; a fail-then-pass is "flaky"
make e2e FRESH=1         # delete the E2E database and secrets first, then start and run
make e2e-flaky           # only the tests quarantined as flaky
make e2e-down            # stop the E2E stack (FRESH=1 also deletes its data)
make test-infra          # unit tests of the framework itself: no stack, no browser
```

The E2E stack is the Compose project `skyhaul-e2e` with its own ports (web UI on http://127.0.0.1:28080, API on http://127.0.0.1:28000), volumes and generated `.env.e2e`. It never touches the dev stack. Results go to `e2e-results/`, Allure data to `allure-results/`. `make e2e-up` rebuilds the images, so run it again after a change in `web/` or `services/`.

The dependencies live in the `e2e` uv group, so `make test` and the unit CI job never collect `tests/`.

## Writing a test

```python
def test_arm_command_is_acknowledged(skyhaul: Skyhaul) -> None:
    drone = skyhaul.drones.launch()  # simulated, registered and live

    sent = skyhaul.dispatcher.api.drones.send(drone.id, "ARM")

    answered = skyhaul.waiter.wait_until(
        lambda: skyhaul.dispatcher.api.commands.get(sent.id),
        lambda command: command.status in FINAL_COMMAND_STATUSES,
        description=f"the drone's reply to ARM {sent.id}",
    )
    assert answered.status is CommandStatus.ACKED
```

- Ask for `skyhaul`. Never construct a client, and never ask for settings, a namespace or a timeout: a check in `make test-infra` refuses it.
- **Actors.** You start as the admin (`skyhaul.api`). `skyhaul.dispatcher` and `skyhaul.viewer` sign in on first use and are shared by the worker, so never log them out or change their users. For logout and session tests take your own with `skyhaul.new_actor(StaffRole.VIEWER)`; it is retired with the test. Visitors come in a later pull request.
- Use only your own drones: `skyhaul.drones.register()` for one nobody simulates, `skyhaul.drones.launch()` for one that answers. No global counts, no clearing.
- Wait with `skyhaul.waiter.wait_until(...)`. Never sleep.
- Read the database through a named query in `infra/db`; add one if it is missing. Set state up through the API, never with database writes.
- A test that is flaky or must not run goes into [`quarantine.yaml`](quarantine.yaml) by hand, with a reason and a link. Only a person takes it out again.

## Writing a browser test

```python
def test_dispatcher_sends_a_command_from_the_form_and_sees_it_acked(skyhaul: Skyhaul) -> None:
    courier = skyhaul.drones.launch()
    fleet = skyhaul.dispatcher.ui.fleet.open()  # signed in and live
    fleet.fleet.row(courier.id).select()

    fleet.command_form.send("ARM")

    expect(fleet.command_log.latest.status.text).to_have_text("ACKED")
    (command,) = skyhaul.api.drones.commands(courier.id)  # the server agrees
    assert command.status is CommandStatus.ACKED
```

- A browser test belongs here only for a critical journey that no lower layer can prove (see the `choosing-tests` skill).
- `skyhaul.ui` is the admin's tab; every actor has `.ui`. A tab is new for each test and starts with empty `localStorage`; the sign-in behind it is reused.
- Set up through `skyhaul.api` and `skyhaul.drones`, never by driving the UI. Check the outcome through the API too.
- Use Playwright's `expect` (it is the only thing a test imports from Playwright). Never sleep or wait for `networkidle`.
- Other tests' drones and alerts are on the same page. Find yours by id, and filter the alerts to your drone before you count or remove.
- Check that something is absent (`to_have_count(0)`) only after the thing it would sit on is shown.
- **Login and logout** tests: `clerk = skyhaul.new_actor(role)`, then `ui = skyhaul.signed_out_ui()` and `ui.login.open().sign_in(clerk.credentials)`. That tab records nothing, and the login form refuses a password anywhere else.

**Page objects** live in `infra/ui`: a *page* is a route (`pages/`), a *panel* a region of a page (`panels/`), a *widget* a reusable control (`widgets/`). Each gets its root from outside, exposes actions and locators, and never asserts. Locate by role and label first, then `data-testid`. Add a member when a test needs it.

## Debugging a browser test

```sh
make e2e HEADED=1 SLOWMO=300 WORKERS=1 ARGS="-k command"      # watch it
# step through with the Inspector; the multiplier keeps the test timeout from cutting you off
PWDEBUG=1 E2E_TIMEOUT_MULTIPLIER=40 make e2e HEADED=1 WORKERS=1 ARGS="-k command"
uv run --group e2e playwright show-trace <trace.zip>          # after a failure
```

A failed test leaves, for each tab it used, a trace, a video and a screenshot, plus the browser log, in the Allure report and in `e2e-results/evidence/main/<test>/attempt-N/` (cleared by the next `make e2e`). A passing test leaves nothing. All of it is scrubbed of tokens, cookies and passwords; if that cannot be shown for an artifact, a `... withheld` note replaces it and says why. The `signed_out_ui()` tab has only the browser log. Do not pass pytest-playwright's `--tracing`, `--video` or `--screenshot`: they are refused because they do not scrub. `HEADED=1` changes nothing about what is recorded.

## Suite setup and teardown

Three fixtures work at class and module scope: `skyhaul_api` (the worker's admin), `skyhaul_db` (`postgres` and `redis`) and, per class, `suite_drones` (drones in the class's own namespace).

```python
class TestRegisteredDrone:
    @pytest.fixture(scope="class")
    @classmethod
    def courier(cls, suite_drones: DroneFactory) -> Drone:
        return suite_drones.register(name="Suite courier")

    def test_registered_drone_is_served_to_a_viewer(self, skyhaul, courier):
        assert skyhaul.viewer.api.drones.get(courier.id).name == "Suite courier"

    def test_registered_drone_is_stored_in_the_database(self, skyhaul_db, courier):
        assert skyhaul_db.postgres.drone(courier.id) is not None
```

A browser suite works the same way: see `ui/test_viewer.py`, where one drone with an alert serves the whole class.

The class's namespace and drones are removed when the class is done, even if tests failed; a cleanup failure shows as a teardown error beside the results. For anything else a class creates, `yield` it and remove it after the `yield`. Tests only **read** suite data (a test that changes a drone makes its own), and a rerun does not set the class up again. The class stays on one xdist worker.
