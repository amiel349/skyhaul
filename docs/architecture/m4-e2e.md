# M4 end-to-end test framework

Proposed for approval. The first delivery is one dispatcher logging in and seeing a specific simulated drone move. The test spans the browser, fleet API, broker, simulator, ingestor and Socket.IO connection. The implementation issues, in order, cover [the skeleton](https://github.com/amiel349/skyhaul/issues/100), [CI evidence](https://github.com/amiel349/skyhaul/issues/101), [dispatcher journeys](https://github.com/amiel349/skyhaul/issues/102) and [remaining stack tests](https://github.com/amiel349/skyhaul/issues/103).

## Fixtures and ownership

Run one disposable stack per CI shard. Allocate each xdist worker a lower-case alphanumeric prefix derived from the run and worker instance. Allocate a fresh namespace under it for every attempt, including retries and replacement workers. Enforce ADR 0004's 16-character limit and reject the reserved `sb` prefix. A worker owns its synthetic staff actors and all resources it creates. Staff see across namespaces, so every lookup, event predicate and bulk action must identify an owned resource. This is fixture isolation within one organization.

Reset the assigned namespace through the simulator before setup. Register the expected drone IDs through the fleet API, then spawn matching simulator drones. Register cleanup as each step succeeds. Close listeners and browser contexts, reset the simulator, and soft-delete owned registry entries through the API even after partial failure. Report cleanup errors alongside the original failure. Reset advances the simulator epoch. It cannot erase a database row or recall telemetry already on the broker. Fresh IDs prevent either from satisfying the next test. Destroy the disposable shard after the run.

Use a generated bootstrap admin credential supplied through the environment. Bootstrap once per shard and create synthetic actors through the public user API. Give each worker an independent setup session and each browser its own fresh context, actor login and refresh family. Keep the setup client's rotating cookies private to that client. Never persist browser storage state. A second observer signs in separately. Refresh through the normal cookie and CSRF flow; the page recovers its in-memory access token on reload.

Budget login calls before dispatch. Count setup, browser observers and one optional diagnostic rerun. Use distinct actors and split the suite into independently limited disposable shards before exceeding five calls per (IP, email) or twenty per IP in a minute. Count reloads and logout against their separate IP limits. On 429 report the route and Retry-After and end setup. Never change a limiter or retry a password in a loop.

## Framework under tests/

| Location | Responsibility |
| --- | --- |
| clients/ | One httpx connection and cookie jar per caller. Mirror PR #95's domain methods, such as drone.send, command.get and alert.list. Return the HTTP response. Keep transport, auth and error reporting in one place. Use a separate authenticated transport for simulator control. |
| clients/ socket listener | Connect to /fleet with Socket.IO auth. Install handlers before connecting, await namespace readiness before acting, and buffer events in a bounded queue. Match event name and resource ID even if the event arrives before the HTTP response. Fail on overflow or disconnect during an expected push. |
| pages/ and components/ | Locate by data-testid. Expose actions, locators and rendered values. Keep assertions in tests. |
| flows/ | Compose page actions into dispatcher journeys such as signing in and opening a drone. |
| fixtures/ | Own actors, namespaces, builders, registration, simulator lifecycle, deadlines and cleanup. |
| api/ and ui/ | Name each test after one acceptance criterion. Use the smallest set of clients or flows that can observe its outcome. |

Use monotonic deadlines across each operation, including connect, response and event matching. Block on a queue or use a Playwright retrying assertion. Bound teardown too. Start with 5 s for local HTTP, 10 s for a rendered position and the configured command timeout plus a watchdog cycle and delivery allowance for TIMED_OUT. Report the resource, expected state and elapsed time on expiry. Use the control API for every injected fault.

## Acceptance criteria and evidence of failure

| Delivery | Observable outcome and lowest layer | Negative control for the PR |
| --- | --- | --- |
| Skeleton | UI. Sign in, find the owned fleet-marker-label by ID and record numeric data-lat and data-lon while stationary. Start its patrol via the API. Await a different coordinate pair on that same marker. This proves real telemetry reaches the rendered map. | Omit the patrol start in a temporary test setup. The movement assertion must expire after the initial marker was visible. |
| CI | A deliberate smoke failure produces a readable trace, masked screenshot and correlated logs. One fail-then-pass rerun is reported as flaky with both attempts and a non-green result. | Plant synthetic canaries in a fixture trace, screenshot input and log fields. Check the unpacked upload and reject an unknown trace format. |
| Session and navigation | UI. Open a protected deep link, log in and reach that route. Reload with the same context, observe a successful real refresh and protected content without entering credentials again. Log out and reload to the login page. Cookie path, navigation and session restoration need a browser. | Block the refresh response on reload in a diagnostic run. The protected-content check must fail. |
| Trails | UI. A moving drone grows data-trail-points, switching trails off gives zero and the preference survives reload; turning it back on shows points as the drone moves. Use a dedicated shard with only this drone moving because the count covers the whole map. | Hold the drone stationary; the growth check must fail. |
| Commands | API E2E. Send ARM and match command.updated by command ID on a dispatcher socket. GET the command and verify ACKED. Inject NACK_NEXT for NACKED with INJECTED, or LINK_LOSS longer than the watchdog deadline for TIMED_OUT. Assert each expected terminal result and the stored state. | Disconnect the listener for the ACK control. Omit each injected fault in separate runs and observe the expected terminal assertion fail. |
| Alerts | API E2E. Inject link loss, match the owned drone's LINK_LOST alert, acknowledge it, and verify the same alert through REST and the update event. | Suppress the fault in setup; the alert predicate must expire. |
| Alert removal | UI. Two signed-in browsers see the same alert IDs first. Remove one, then remove a filtered group scoped to an owned drone. The observer sees the IDs disappear live and an unmatched control alert stays visible. Reload confirms persistence. This proves push handling in another open page. | Disconnect only the observer after its initial list appears. The live disappearance assertion must fail before reload. |

Run negative controls in disposable test setup or a throwaway checkout, capture the failing assertion and a passing restored run. Keep mutations out of the feature PR. A setup error cannot count as proof. Report any product defect with the smallest reproduction.

## CI evidence

Use a separate E2E workflow on pull requests, a bounded job and one disposable stack per shard. Pin actions by full SHA, grant contents: read, disable checkout credential persistence and generate ephemeral credentials on the runner. Use the simulator test profile. Never start or stop the developer's stack automatically.

Record attempt ID, owned resource IDs and validated correlation UUIDs (the command envelope carries the request ID). Join structured service logs on exact correlation IDs; retain only timestamp, service, event code, IDs and outcome. Disable screenshots, snapshots and source collection when recording the trace. Capture it in private temporary storage and produce an allowlisted trace with safe action names and timings. Drop network bodies, headers, cookies, fill values, source, DOM snapshots and embedded resources. Verify the rebuilt trace opens. Mask all credential and identity fields before capturing a screenshot; use a safe masked login view or withhold the image if masking fails. Sanitize exception and assertion output as well. Upload only a newly created, verified artifact directory. Unknown records, failed validation or a canary leak fail the evidence job closed. Discard private intermediates in teardown. Preserve evidence and outcome for each attempt separately.

## Remaining work from issue #19

The matrix covers the command and dispatcher socket round trip, login, movement, logout, deep links, trails, and two-session alert removal. ADR 0018 supersedes the old pre-expiry logout criterion. Keep refresh timing and failure branches at the controlled-clock store and API layers.

After feature coverage, check the real HTTP boundary for health, oversized requests, request ID and unknown routes. Exercise a GoTo map pick through accepted command and movement. Cover an out-of-area warning at the component layer. For mission wiring, exercise link loss during ACTIVE and the simulator-backed dispatch timeout with a deadline derived from the 60 s watchdog setting. Observe the owned mission still ACTIVE after LINK_LOST in the first case and FAILED after DISPATCHING in the second. These are separate from broker outage, publisher crash, replica, load, MCP, schema-generation, accessibility and overnight concurrency work tracked in #19. Leave the parent issue open. Sandbox journeys wait for #87 and a separate scope decision.

## Approval and dependencies

Implement the skeleton, CI, finished-feature coverage and remaining #19 cases in order after design approval. Request separate approval for changes to root dependency configuration, the Makefile, product hooks or existing workflows. Missing test IDs belong in a small dedicated PR. Run make check, each added suite, two workers where the test supports parallel execution, and the negative controls before opening its PR. Starting a local stack requires the operator's approval.
