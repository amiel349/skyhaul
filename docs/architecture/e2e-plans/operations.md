# Deployment and failure evidence

## Failure artifacts survive the upload gate

**Opt-in UI and API · fake drone.** Send ARM from the page, wait for ACKED, then send RETURN_HOME through the dispatcher API and deliberately fail. The intended outcome is a failed test whose trace, video, screenshot and correlated service logs survive scrubbing and the upload gate. Scrubber unit tests cannot exercise recording and CI publication together. Run only on explicit canary selection and inspect the gated artifacts.

[test_canary_fails_on_purpose_after_commands_from_the_page_and_the_api](../../../tests/canary/test_canary.py#L18)

## Deferred deployed HTTP probes

The API foundation backlog names three inexpensive API checks. Keep them together in a deployment smoke plan. None needs an actor with mutable state, a drone or a browser. [Issue #19](https://github.com/amiel349/skyhaul/issues/19)

- **Public health.** Call /healthz at the deployed API origin and expect a successful response. This proves the public route is reachable. Worker setup already gates /readyz and service integration covers dependency failures.
- **Unknown API route returns JSON with the supplied request ID.** Through the web proxy, request an unknown /api/v1 path with a fresh valid ID. Verify JSON 404 and the same ID in both response body and response header. The client’s locally generated correlation ID cannot prove header propagation.
- **Oversized API request returns 413.** Through the intended deployed HTTP entry point, send benign JSON slightly larger than 64 KiB to an authenticated, body-reading endpoint on owned data. Check the 413 response. This exercises deployed body limits; schema and malformed-input cases stay in service tests. Keep raw bodies and headers out of evidence.

[Service error tests](../../../services/api/tests/test_errors.py) · [Readiness integration](../../../services/api/tests/integration/test_readyz.py)
