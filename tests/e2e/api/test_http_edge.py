"""The deployed HTTP edge: the API's public listener and the web origin's proxy."""

from __future__ import annotations

from http import HTTPStatus

from tests.infra.skyhaul import Skyhaul


def directives_of(policy: str) -> dict[str, str]:
    """``"a x; b y"`` as ``{"a": "x", "b": "y"}``."""
    pairs = (part.strip().split(" ", 1) for part in policy.split(";") if part.strip())
    return {name: (rest[0] if rest else "") for name, *rest in pairs}


class TestHttpEdge:
    def test_public_api_origin_serves_liveness(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.public_liveness()

        assert (answer.status, answer.media_type, answer.state) == (
            HTTPStatus.OK,
            "application/json",
            "ok",
        )

    def test_web_app_is_served_with_its_security_headers(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.web_app_page()

        assert (answer.status, answer.media_type) == (HTTPStatus.OK, "text/html")
        policy = directives_of(answer.security_policy)
        # Only the app's own code runs, and Cloudflare's human check (issue #314) in its frame;
        # nothing can frame the app, and no plugin or base change.
        assert {name: policy.get(name) for name in ("default-src", "script-src", "frame-src")} == {
            "default-src": "'self'",
            "script-src": "'self' https://challenges.cloudflare.com",
            "frame-src": "https://challenges.cloudflare.com",
        }
        assert policy.get("frame-ancestors") == "'none'"
        assert policy.get("object-src") == "'none'"
        assert policy.get("base-uri") == "'self'"
        # HTTPS for a year, this host only: no includeSubDomains, no preload.
        assert answer.transport_security == "max-age=31536000"

    def test_unknown_proxied_api_route_returns_a_correlated_json_404(
        self, skyhaul: Skyhaul
    ) -> None:
        answer = skyhaul.edge.unknown_proxied_route()

        assert (answer.status, answer.media_type, answer.error) == (
            HTTPStatus.NOT_FOUND,
            "application/json",
            "not_found",
        )
        # The id the server returned, in its header and its body, is the one that was sent.
        assert answer.header_request_id == answer.sent_request_id
        assert answer.body_request_id == answer.sent_request_id

    def test_proxy_forwards_the_viewers_token_to_chat(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.chat_message(skyhaul.viewer)

        assert (answer.status, answer.error) == (HTTPStatus.FORBIDDEN, "sandbox_required")

    def test_proxy_returns_the_api_body_limit_error(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.oversized_alert_preview(skyhaul.dispatcher)

        assert (answer.status, answer.media_type, answer.error) == (
            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            "application/json",
            "payload_too_large",
        )
