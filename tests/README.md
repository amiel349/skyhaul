# End-to-end tests

pytest (and, from a later pull request, Playwright) against a running stack. Design: [`docs/architecture/m4-e2e.md`](../docs/architecture/m4-e2e.md), decisions: [ADR 0021](../docs/adr/0021-e2e-framework.md).

```sh
make e2e-up              # start the isolated E2E stack; safe beside `make up`
make e2e                 # the suite on 4 workers (WORKERS=N to change)
make e2e E2E_RETRIES=1   # up to 3 attempts per test, as CI will; a fail-then-pass is "flaky"
make e2e FRESH=1         # delete the E2E database and secrets first, then start and run
make e2e-flaky           # only the tests quarantined as flaky
make e2e-down            # stop the E2E stack (FRESH=1 also deletes its data)
make test-infra          # unit tests of the framework itself: no stack, no browser
```

The E2E stack is the Compose project `skyhaul-e2e` with its own ports (API on http://127.0.0.1:28000), volumes and generated `.env.e2e`. It never touches the dev stack. Results go to `e2e-results/`, Allure data to `allure-results/`.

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

The class's namespace and drones are removed when the class is done, even if tests failed; a cleanup failure shows as a teardown error beside the results. For anything else a class creates, `yield` it and remove it after the `yield`. Tests only **read** suite data (a test that changes a drone makes its own), and a rerun does not set the class up again. The class stays on one xdist worker.
