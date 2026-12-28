# Deployment and failure evidence

## Failure artifacts survive the upload gate

**Opt-in UI and API · fake drone.** Send ARM from the page, wait for ACKED, then send RETURN_HOME through the dispatcher API and deliberately fail. The intended outcome is a failed test whose trace, video, screenshot and correlated service logs survive scrubbing and the upload gate. Scrubber unit tests cannot exercise recording and CI publication together. Run only on explicit canary selection and inspect the gated artifacts.

[test_canary_fails_on_purpose_after_commands_from_the_page_and_the_api](../../../tests/canary/test_canary.py)

## Deployed HTTP

Four independent API tests in one class, with no drone, browser or simulator. Each sends one request after the usual readiness gate and runs against the E2E stack. The framework's `skyhaul.edge` offers one fixed-route probe for each; it alone chooses between the two configured origins, signs the request, builds the padded body and applies the normal request deadline. A probe returns only the status, media type, error code, a status field and the request ids, and logs only the method, URL, status and correlation ID. A test has no raw response, URL, header or HTTP client. Each attempt sends a new request ID.

### Public liveness

**API · no drone.** Anonymous GET of the unversioned `/healthz` at the API origin returns 200 and the public `{"status": "ok"}`. The deployed listener exposes the public alias. Flask covers its contents, and stack startup probes `/readyz`, a different route.

[test_public_api_origin_serves_liveness](../../../tests/e2e/api/test_http_edge.py)

### Content-Security-Policy on the app page

**API · no drone.** Anonymous GET of `/` on the **web** origin returns the HTML page with a `Content-Security-Policy`. The test requires `default-src` and `script-src` of `'self'`, `frame-ancestors 'none'`, `object-src 'none'` and `base-uri 'self'`, and `Strict-Transport-Security: max-age=31536000` (no `includeSubDomains`, no `preload`). The headers come from nginx (`deploy/web/security-headers.conf`), which no lower test layer runs, and a location with its own `add_header` silently drops the server's. Whether the policy lets the app work is proven by every UI journey on the same image; a browser sweep in both themes reported no violation when it was added.

[test_web_app_is_served_with_its_security_headers](../../../tests/e2e/api/test_http_edge.py)

### Unknown proxied route

**API · no drone.** GET a reserved nonexistent `/api/v1/` path on the **web** origin with a fresh UUID. The test requires 404, a JSON `not_found` error, and that the sent UUID, the `request_id` of the JSON body and the `X-Request-ID` header the server returned are all equal. nginx could serve the SPA or lose the response header; Flask tests bypass nginx.

[test_unknown_proxied_api_route_returns_a_correlated_json_404](../../../tests/e2e/api/test_http_edge.py)

### Viewer token through the chat proxy

**API · no drone.** The worker’s viewer sends one message through nginx. A 403 with Copilot’s `sandbox_required` code proves the proxy reached chat with the bearer token intact. A missing token yields 401. The check needs only a viewer login and one request with the usual HTTP deadline.

[test_proxy_forwards_the_viewers_token_to_chat](../../../tests/e2e/api/test_http_edge.py)

### Body limit through the proxy

**API · no drone.** As the worker's dispatcher, POST a valid dry-run preview to `/api/v1/alerts/remove` through the web origin. It filters by a unique, syntactically valid drone ID that nobody registered, and the JSON is padded with legal whitespace to 65,537 UTF-8 bytes. The test requires a JSON 413 with `payload_too_large`. A plain 413 could come from nginx, and nginx buffers the request, so an early close by the API could have shown as a 502. This also checks the real app limit on a route that reads the body. If the limit regresses, a dry run still cannot remove data. One call counts towards the dispatcher's bulk limit, retries included.

[test_proxy_returns_the_api_body_limit_error](../../../tests/e2e/api/test_http_edge.py)

[Flask error tests](../../../services/api/tests/unit/test_errors.py) · [Error answers over HTTP](../../../services/api/tests/api/edge/test_errors.py) · [Liveness and readiness](../../../services/api/tests/api/edge/test_health.py) · [nginx routes](../../../deploy/web/nginx.conf) · [Dry-run handler](../../../services/api/src/skyhaul_api/alerts/routes.py)
