# M4 end-to-end test framework

The smoke test follows one drone from the simulator to the dispatcher's map. Use an authenticated dispatcher page and an API client. Send ARM, await its ACK, send TAKEOFF to 6 m and await its ACK and the first position. A landed drone emits heartbeat and battery telemetry. Takeoff starts the POSITION job and gives the browser a stationary horizontal baseline.

Send GOTO to a point 0.001 degrees north of home (about 111 m) inside the demo area. Wait for the **same marker** to reach that target latitude from the hovering baseline. This crosses multiple four-decimal coordinate steps. The simulator adds a position offset only when GPS_DRIFT is active. The negative control omits GOTO after takeoff and must fail at the displacement assertion.

```python
def test_dispatcher_sees_own_drone_move_north(fleet_page, hovering_drone):
    marker = fleet_page.marker(hovering_drone.id)
    expect(marker.label).to_have_attribute(
        "data-lat", latitude_text(hovering_drone.home["lat"]), timeout=10_000
    )
    hovering_drone.go_north()
    expect(marker.label).to_have_attribute(
        "data-lat", latitude_text(hovering_drone.target_lat), timeout=15_000
    )
```

The example shows the fixture, action and assertion boundary. Page and component objects locate by data-testid and expose actions or observations. The test owns the assertion. Flows compose these objects into journeys.

## Fixture lifecycle

1. **Shard.** Start one disposable stack. Generate credentials, bootstrap the admin and create synthetic staff through the public user API. Set MISSION_DISPATCH_TIMEOUT_S to 5 in the test ingestor's environment. Use its configured value plus a sweep cycle and delivery margin as the test deadline.
2. **Worker.** Own one HTTP client per caller and one signed-in browser context per actor. Sign in the context once through its same-origin request client. Playwright shares that cookie jar with its pages. The second observer uses a separate actor and context. Only session and navigation criteria enter credentials in the login form, in a fresh context.
3. **Attempt.** Allocate a fresh non-sb namespace under the worker prefix, reset it and register its drone through the API. Subscribe on /fleet before spawning. Open a fresh page. Each page restores the in-memory token through refresh. Restore any changed origin preferences before the next test. Never save, clone or move browser storage state.
4. **Cleanup.** Register cleanup immediately after each successful allocation. Close the page and listener, reset the namespace and soft-delete the drone. Report cleanup failures alongside assertion failures. Close contexts and clients at worker shutdown. Fresh IDs keep old database rows and broker deliveries out of subsequent attempts. See [ADR 0004](../adr/0004-test-isolation.md).

Budget logins across the runner IP (5/minute per email and 20/minute total), including the bootstrap, observers and diagnostic reruns. Count page opens, explicit reloads, session setup and both alert observers against the 30/minute refresh limit. Coordinate admissions across workers with a shared, bounded time-window scheduler before navigation or auth calls. Include capacity for startup refreshes on the login route. Keep refresh and login budgets separate. Record 429 as a setup failure with Retry-After.

## Clients and waits

The HTTP client mirrors the Flask suite's domain methods and returns original responses. Simulator control has its own token and transport. All faults enter through that interface. Each Socket.IO listener joins with auth, subscribes only to needed event types and checks owned drone or alert IDs **before** enqueueing. Staff receive the whole fleet. A bounded buffer retains relevant events that beat the HTTP response. Match command updates against the returned command ID. Surface disconnects or overflow of owned events.

Use monotonic deadlines for event waits, explicit HTTP and UI timeouts and bounded teardown. Block on notifications or Playwright state changes. On timeout report the resource and expected outcome. Keep response bodies, headers and credentials out of exceptions.

## Coverage

| Criterion | Observable result | One failing control per criterion |
| --- | --- | --- |
| Live map | UI sees the owned hovering drone move north after GOTO. | Withhold GOTO. |
| Session and navigation | UI follows a protected link through login, restores it by real refresh on reload, and requires login after logout. | Block the reload refresh and check that the protected-content assertion fails. |
| Trails | A per-drone rendered trail count grows for the moving marker. Toggling off hides it and survives reload. Toggling on shows it again. Land a small data-attribute hook PR before this test. | Hold that drone stationary while another worker's drone moves. |
| Command ACK, NACK and timeout | For each case, match command.updated on the dispatcher socket and verify the same command via GET. Expect ACKED normally, NACKED with INJECTED after NACK_NEXT, and TIMED_OUT under LINK_LOSS. | For ACK, disconnect the listener. For each fault case omit its fault. |
| Alerts | Match LINK_LOST for an owned drone, acknowledge it, observe the update and read it back. | Omit the link-loss fault. |
| Removal | Two independent browser sessions see the same IDs. Single and drone-filtered removal disappear live for the observer, an unmatched alert stays, and reload confirms persistence. | Disconnect the observer before removal. |

Run a failing control after setup succeeds, then restore the behavior and run the same assertion. Record both results. Keep labels, validation and store timing at component or unit level. Remaining stack checks from #19 cover health and HTTP errors, map-picked GoTo, a mission that stays ACTIVE during link loss, and DISPATCHING becoming FAILED at the configured deadline. ADR 0018 supersedes the old pre-expiry logout check.

## CI and evidence

Use a separate SHA-pinned workflow with read-only permissions, a bounded runtime and generated runner-only credentials. A fail-then-pass rerun stays visible as flaky with both attempts and a non-green result.

Record a standard Playwright trace. Maintain an in-memory registry of generated passwords, bearer and control tokens, rotated refresh and CSRF values for all actors, including browser responses. Scrub exact values and their observed encoded forms in decompressed ZIP members, then repack and independently scan the decompressed output and member names. Omit trace screenshots and source capture where credentials might be visible in pixels. Remove cookie and authorization headers, and withhold bodies or attachments whose safety cannot be verified. Capture a separate masked screenshot. Keep only allowlisted structured log fields matched by correlation ID. Check failure output as well. Use synthetic canaries and open the sanitized trace in the viewer. On a failed check withhold the artifact. Upload only sanitized files, retain them for three days and discard private originals at teardown.
