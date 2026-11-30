# End-to-end tests

Playwright and pytest against a running stack. Design: [`docs/architecture/m4-e2e.md`](../docs/architecture/m4-e2e.md), decisions: [ADR 0021](../docs/adr/0021-e2e-framework.md).

```sh
make e2e-up   # start the stack with raised auth limits (deploy/compose.e2e.yaml) and the simulator
make e2e      # uv run --group e2e pytest tests -n 4; stops with a message if the stack is not up
```

The dependencies live in the `e2e` uv group, so `make test` and the unit CI job do not install a browser stack and never collect `tests/`. Install the browser once with `uv run --group e2e playwright install chromium`.

This folder is a skeleton: the framework arrives in the next pull requests (build plan in the design note).

```
tests/
  conftest.py       # settings, browser, contexts, page, skyhaul, evidence hooks
  infra/            # settings, facade, api clients, db (Postgres, Redis), drones, sim, events, ui, evidence
  api/              # API end-to-end tests (no browser)
  ui/               # browser tests
  infra_tests/      # unit tests of the test infrastructure itself (fakes, no stack)
```
