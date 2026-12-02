# Deployment and failure evidence

## Failure artifacts survive the upload gate

**Opt-in UI and API · fake drone.** Send ARM from the page, wait for ACKED, then send RETURN_HOME through the dispatcher API and deliberately fail. The intended outcome is a failed test whose trace, video, screenshot and correlated service logs survive scrubbing and the upload gate. Scrubber unit tests cannot exercise recording and CI publication together. Run only on explicit canary selection and inspect the gated artifacts.

[test_canary_fails_on_purpose_after_commands_from_the_page_and_the_api](../../../tests/canary/test_canary.py)

## PR 7 proposal · deployed HTTP

Three independent API tests in one class. Each sends one request after the usual readiness gate. All use the running E2E stack and need no drone or browser.

| Proposed test | Action and passing observation | What only the deployed check proves |
|---|---|---|
| `test_public_api_origin_serves_liveness` | Anonymous GET of the unversioned `/healthz` at the API origin returns 200 and the public OK response. | The deployed listener exposes the public alias. Flask covers its contents. Stack startup already probes `/readyz`, a different route. |
| `test_unknown_proxied_api_route_returns_a_correlated_json_404` | GET a reserved nonexistent `/api/v1/` path on the **web** origin with a fresh UUID. Require 404, JSON error, and equality of the sent UUID, JSON request ID and actual response `X-Request-ID`. | nginx could serve the SPA or lose the response header. Flask tests bypass nginx. |
| `test_proxy_returns_the_api_body_limit_error` | As a dispatcher, POST a valid dry-run preview to `/api/v1/alerts/remove` through the web origin. Filter by a unique, syntactically valid staff drone ID (no registration). Pad the JSON with legal whitespace to 65,537 UTF-8 bytes. Require JSON 413 with `payload_too_large`. | A plain 413 can come from nginx. This also checks the real app limit on a route that reads the body. If the limit regresses, dry-run still cannot remove data. |

**Framework.** Expose named, fixed-route probes through the facade and the dispatcher's API. The framework alone chooses between the two configured origins, authenticates, encodes the padded bytes and sets normal request deadlines. Reuse transport logging and secret handling. Return only status, media type, safe error/status fields and the one response ID. The current transport returns decoded JSON and records its **outgoing** ID. Keep existing callers' return type. No general raw response, arbitrary URL, headers or HTTP client in test code.

**Isolation and evidence.** Each attempt gets a new request ID. Create the dry-run filter in a function fixture and use the worker's dispatcher. One call counts towards that user's bulk limit, including on retries. No session switching, simulator launch, data deletion, polling or sleeps. Let the fixture own any client teardown. Existing gated results, Allure and scrubbed failure evidence suffice. Log method, safe path, status and correlation ID only for the probes. Withhold unsafe artifacts. Never attach bodies, cookies, credentials, headers or raw HTTP exchanges.

[Flask error tests](../../../services/api/tests/test_errors.py) · [Liveness tests](../../../services/api/tests/test_health.py) · [Readiness integration](../../../services/api/tests/integration/test_readyz.py) · [nginx routes](../../../deploy/web/nginx.conf) · [Dry-run handler](../../../services/api/src/skyhaul_api/alerts/routes.py)
