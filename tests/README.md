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

- Ask for `skyhaul` (and `namespace` for drone ids). Never construct a client in a test.
- Use only your own drones: `namespace.drone_spec()` for one nobody simulates, `launch_simulated_drone` for one that answers. No global counts, no clearing.
- Wait with `skyhaul.waiter.wait_until(...)`. Never sleep. Take longer timeouts from `settings.timeouts`.
- Read the database through a named query in `infra/db`; add one if it is missing. Set state up through the API, never with database writes.
- A test that is flaky or must not run goes into [`quarantine.yaml`](quarantine.yaml) by hand, with a reason and a link. Only a person takes it out again.
