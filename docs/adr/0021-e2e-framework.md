# 0021 · End-to-end test framework

Status: accepted · 2026-11-30

Design note: [`docs/architecture/m4-e2e.md`](../architecture/m4-e2e.md). Builds on [ADR 0004](0004-test-isolation.md) (isolation by namespace plus reset). Replaces the earlier M4 plan (issues #100 to #103 and the unmerged `test/m4-framework` branch).

## Context

The earlier M4 design was built around a shared login scheduler: every worker asked one scheduler for a slot before it signed in or refreshed, so the whole run stayed under the API's limits (5 sign-ins a minute per user, 20 per address, 30 session refreshes a minute per address). All workers on one CI runner share an address, so this was needed. It made the framework slow, hard to read, and the branch grew around it.

The new design keeps what was sound in the earlier work (a facade, page objects, API setup instead of UI setup) and drops what made it fragile.

## Decision

1. **The auth limits are configurable, and the E2E stack raises them.** `LOGIN_LIMIT_PER_IP_EMAIL`, `LOGIN_LIMIT_PER_IP` and `SESSION_LIMIT_PER_IP` (requests per minute) are API settings. Unset, they keep today's values (5, 20, 30), so dev and the demo do not change. `deploy/compose.e2e.yaml` raises them for the E2E stack only. The limits themselves stay proven by the API integration tests. Rejected: the shared login scheduler, which is slower and harder to read.
2. **A fake drone for most UI tests, the real simulator for a marked set.** A `FakeDrone` publishes contract-valid telemetry and answers commands through the broker, so alerts, battery and command results are exact and instant, and still pass through the real ingestor, database, Redis and Socket.IO. A small `real_sim` set uses the simulator for live movement, missions, visitor sandboxes and one journey per fault. Rejected: all real simulator (slow, imprecise), all fake (never proves the real drone works).
3. **Allure for the report.** Steps, attachments and history in one page. Rejected: pytest-html, which is lighter but has no history or steps.
4. **Start over rather than finish the earlier branch.** The earlier work is small and built around the scheduler. Useful pieces, such as its event buffer, are copied in.

5. **The E2E stack is isolated from the dev stack.** Its own Compose project (`skyhaul-e2e`), volumes, networks, API image, ports on 127.0.0.1 and generated `.env.e2e`. `tools/e2e_stack.py` fixes the project name, runs Compose with a clean environment and refuses a config that is not isolated. A run owns its stack; `FRESH=1` deletes only the E2E volumes first. A test that needs an empty system is marked `skyhaul_empty_system` and runs in its own job on a new stack (added with the first such test). Rejected: sharing the dev stack, where a test run could change dev data and a reset could delete it.
6. **Retries are recorded, quarantine is manual.** Up to 3 attempts per E2E test in CI, off by default locally (`E2E_RETRIES=1`), never for the framework's unit tests. A fail-then-pass is reported as flaky in the summary and a JSON results file. `tests/quarantine.yaml` (validated; a stale id fails the run) marks tests `skyhaul_flaky` or `skyhaul_skip`; the main run skips both and `make e2e-flaky` runs the flaky set. Only a person removes an entry: no code removes or downgrades one, so a lucky green run cannot bring a flaky test back. Rejected: automatic un-quarantine.
7. **Three kinds of waiting, one table of timeouts.** Playwright `expect` for the UI, blocking on notification for pushed events, and `Waiter.wait_until` for polled state. All timeouts are one frozen `Timeouts` object with one multiplier.
8. **Actors by composition, and no plumbing in tests.** An `Actor` is a signed-in user as one test acts through it: its `api` and its `ui`. `skyhaul` starts as the admin; the dispatcher and viewer sign in on first use and are shared per worker; `new_actor(role)` is a separate user retired with the test. Visitors will be new per test (a later pull request). Tests handle no settings, namespaces or timeouts. Rejected: a base class per role, and a fixture per role.
9. **Suites own their data.** `skyhaul_api` and `skyhaul_db` serve class and module setup. `suite_namespace` and `suite_drones` give a class its own namespace, cleaned like a test's, and keep the class on one worker. A rerun keeps suite data, which extends the fresh-namespace-per-attempt rule of ADR 0004: it holds for per-test namespaces, and suite data is read-only for tests. pytest is capped below 9.2 so that xdist grouping works.

10. **The E2E stack serves the web UI the way production would.** A `web` service in the E2E overlay only: the built app behind unprivileged nginx on its own loopback port, proxying `/api` and `/socket.io` with the browser's `Host` and `Origin`. Rejected: the Vite dev or preview server, which is a development tool, runs outside the isolation guard and proxies differently.
11. **The framework owns the browser and its sessions.** One lazy browser per worker (not pytest-playwright's `browser` fixture, which renames tests and cannot be lazy with a defined teardown), one context per shared role signed in through its own request client, no saved storage state, a new tab per test and actor, a replaced context after a failure. Rejected: one saved login reused by all contexts, which the API revokes as a replay.
12. **Artifacts are scrubbed, then checked, or they are withheld.** Every trace member is rewritten and the result verified by separate code; a binary reaches the report only if those exact bytes were approved. Passwords are typed only in contexts that record nothing. Tracing restarts for each test, because a later chunk carries the earlier tests' network log. Rejected: pytest-playwright's built-in recording (unscrubbed), and trusting the scrubber without a second check.
13. **A fake drone listens on a queue of its own.** `fleet.cmd` is a topic exchange, so an exclusive queue per radio, bound to `drone.<id>.*` for its fake drones, gets copies of their commands while the simulator keeps its own queue and ignores drones it does not know. No product topology changes. It signs in as a broker user of the E2E stack only, which cannot read a service's queue or send a command. All the fake drones of a factory share one thread, which owns the connection and their state. Rejected: consuming `drone_sim.cmd` (competing consumers would split the commands), running the suite without the simulator (the `real_sim` set needs it), the broker's admin user, and a thread and connection per fake drone.
14. **The E2E stack times a command out after 3 s.** Only the overlay sets `COMMAND_TIMEOUT_S`; the 10 s default stays proven by the ingestor's own tests. Rejected: a test that waits 10 s for every `TIMED_OUT`.

Consequences of the framework shape, all in the design note: one browser per worker, one signed-in context per role per worker, a new page per test, a fresh namespace per test, pytest-xdist inside one stack and CI shards outside, artifacts (trace, video, logs) kept on failure only.

## Consequences

- Three settings are the only product changes; the compose override is test infrastructure. Risk: the override is the one place the E2E stack differs from production; the limits are covered elsewhere on purpose.
- `tests/` has its own dependency group (`e2e`) and stays out of `make test` and the unit CI job. `make e2e` runs it against a running stack.
- A test that fails and then passes on a rerun is reported as flaky, never as a plain pass.
- Issues #100 to #103 are closed with a link to the design note.
