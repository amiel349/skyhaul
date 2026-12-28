"""The edge probes against fake origins: which origin each one asks, what it sends and logs,
and how little of the answer it returns."""

from __future__ import annotations

import json
from http import HTTPStatus
from unittest.mock import Mock

import httpx

from tests.client.edge import API_BODY_LIMIT_BYTES, EdgeProbes, padded_json
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import StaticToken


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Zq81vK"])


def _probes(
    api: httpx.Response, web: httpx.Response
) -> tuple[EdgeProbes, list[httpx.Request], FrameworkLog]:
    seen: list[httpx.Request] = []

    def origin(answer: httpx.Response, base: str) -> httpx.Client:
        def serve(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return answer

        return httpx.Client(base_url=base, transport=httpx.MockTransport(serve))

    log = FrameworkLog(Redactor())
    probes = EdgeProbes(origin(api, "http://api.test"), origin(web, "http://web.test"), log)
    return probes, seen, log


def _actor() -> Mock:
    return Mock(token=StaticToken(Secret(_canary("Token"))))


def test_the_padded_body_is_valid_json_of_exactly_the_size_asked() -> None:
    content = padded_json({"dry_run": True}, API_BODY_LIMIT_BYTES + 1)

    assert len(content) == 65_537
    assert json.loads(content) == {"dry_run": True}


def test_each_probe_asks_its_own_origin_and_a_new_request_id_every_time() -> None:
    probes, seen, _ = _probes(
        httpx.Response(HTTPStatus.OK, json={"status": "ok"}), httpx.Response(HTTPStatus.NOT_FOUND)
    )

    probes.public_liveness()
    probes.public_liveness()
    probes.unknown_proxied_route()

    assert [(r.url.host, r.url.path) for r in seen] == [
        ("api.test", "/healthz"),
        ("api.test", "/healthz"),
        ("web.test", "/api/v1/e2e-no-such-route"),
    ]
    assert len({r.headers["X-Request-ID"] for r in seen}) == 3


def test_the_api_listener_probes_send_the_wrong_method_and_the_request_id_they_are_given() -> None:
    probes, seen, _ = _probes(
        httpx.Response(HTTPStatus.NOT_FOUND, json={"error": "not_found"}),
        httpx.Response(HTTPStatus.NOT_FOUND),
    )

    probes.unknown_api_route()
    probes.liveness_with_a_wrong_method()
    sent = probes.unknown_api_route_with_request_id("not-a-uuid")
    unsent = probes.unknown_api_route_with_request_id(None)

    assert [(r.method, r.url.host, r.url.path) for r in seen] == [
        ("GET", "api.test", "/api/v1/e2e-no-such-route"),
        ("DELETE", "api.test", "/healthz"),
        ("GET", "api.test", "/api/v1/e2e-no-such-route"),
        ("GET", "api.test", "/api/v1/e2e-no-such-route"),
    ]
    assert seen[2].headers["X-Request-ID"] == sent.sent_request_id == "not-a-uuid"
    assert "X-Request-ID" not in seen[3].headers
    assert unsent.sent_request_id == ""


def test_the_web_page_probe_asks_the_web_root_and_returns_its_security_headers() -> None:
    page = httpx.Response(
        HTTPStatus.OK,
        text="<!doctype html>",
        headers={
            "Content-Type": "text/html",
            "Content-Security-Policy": "default-src 'self'",
            "Strict-Transport-Security": "max-age=31536000",
        },
    )
    probes, seen, _ = _probes(httpx.Response(HTTPStatus.OK), page)

    answer = probes.web_app_page()

    (request,) = seen
    assert (request.url.host, request.method, request.url.path) == ("web.test", "GET", "/")
    assert (answer.status, answer.media_type) == (HTTPStatus.OK, "text/html")
    assert answer.security_policy == "default-src 'self'"
    assert answer.transport_security == "max-age=31536000"


def test_the_oversized_preview_goes_through_the_web_origin_signed_and_over_the_limit() -> None:
    probes, seen, _ = _probes(
        httpx.Response(HTTPStatus.OK), httpx.Response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    )

    probes.oversized_alert_preview(_actor())

    (request,) = seen
    assert (request.url.host, request.method, request.url.path) == (
        "web.test",
        "POST",
        "/api/v1/alerts/remove",
    )
    assert request.headers["Authorization"] == f"Bearer {_canary('Token')}"
    assert len(request.content) == API_BODY_LIMIT_BYTES + 1
    assert json.loads(request.content)["dry_run"] is True


def test_a_probe_returns_only_the_safe_fields_and_logs_no_secret() -> None:
    answer = httpx.Response(
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        json={"error": "payload_too_large", "detail": _canary("Detail"), "request_id": "abc"},
        headers={"X-Request-ID": "abc", "Set-Cookie": f"s={_canary('Cookie')}"},
    )
    probes, _, log = _probes(httpx.Response(HTTPStatus.OK), answer)

    result = probes.oversized_alert_preview(_actor())

    assert (result.status, result.media_type, result.error) == (
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        "application/json",
        "payload_too_large",
    )
    assert (result.body_request_id, result.header_request_id) == ("abc", "abc")
    assert "Canary" not in repr(result)
    (line,) = (json.loads(text) for text in log.text().splitlines())
    assert (line["method"], line["status"]) == ("POST", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    assert line["correlation_id"] == result.sent_request_id
    assert "Canary" not in log.text()
    assert "uthorization" not in log.text()
