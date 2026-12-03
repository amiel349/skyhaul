"""The deployed HTTP edge: the API's public listener and the web origin's proxy."""

from __future__ import annotations

from tests.infra.skyhaul import Skyhaul


class TestHttpEdge:
    def test_public_api_origin_serves_liveness(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.public_liveness()

        assert (answer.status, answer.media_type, answer.state) == (200, "application/json", "ok")

    def test_unknown_proxied_api_route_returns_a_correlated_json_404(
        self, skyhaul: Skyhaul
    ) -> None:
        answer = skyhaul.edge.unknown_proxied_route()

        assert (answer.status, answer.media_type, answer.error) == (
            404,
            "application/json",
            "not_found",
        )
        # The id the server returned, in its header and its body, is the one that was sent.
        assert answer.header_request_id == answer.sent_request_id
        assert answer.body_request_id == answer.sent_request_id

    def test_proxy_forwards_the_viewers_token_to_chat(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.chat_message(skyhaul.viewer)

        assert (answer.status, answer.error) == (403, "sandbox_required")

    def test_proxy_returns_the_api_body_limit_error(self, skyhaul: Skyhaul) -> None:
        answer = skyhaul.edge.oversized_alert_preview(skyhaul.dispatcher)

        assert (answer.status, answer.media_type, answer.error) == (
            413,
            "application/json",
            "payload_too_large",
        )
