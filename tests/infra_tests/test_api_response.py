"""``ApiResponse`` against a fake server: a success has data, a refusal has an error."""

from __future__ import annotations

from http import HTTPStatus

import httpx
import pytest
from pydantic import ValidationError

from tests.client.domains.auth import AuthApi
from tests.client.domains.feedback import FeedbackApi
from tests.client.domains.health import HealthApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import HttpTransport, ServerError

FEEDBACK = {
    "id": "f-1",
    "created_at": "2026-12-24T10:00:00Z",
    "rating": 4,
    "message": "canary",
    "role": "viewer",
    "context": {"route": None, "app_version": None, "copilot_mode": None, "sandbox_state": None},
}
SIGNED_IN = {
    "access_token": "canary-token",
    "token_type": "Bearer",
    "expires_in": 900,
    "user": {"id": "u1", "email": "a@example.com", "role": "viewer", "is_active": True},
    "csrf_token": "canary-csrf",
}


def _transport(status: int, body: object = None, redactor: Redactor | None = None) -> HttpTransport:
    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status)

    client = httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(server))
    return HttpTransport(client, FrameworkLog(redactor or Redactor()))


def _feedback(status: int, body: object = None, redactor: Redactor | None = None) -> FeedbackApi:
    return FeedbackApi(_transport(status, body, redactor))


def test_a_success_has_its_status_and_its_validated_data() -> None:
    response = _feedback(HTTPStatus.CREATED, FEEDBACK).send({"rating": 4})

    assert response.status_code == HTTPStatus.CREATED
    assert response.error == ""
    assert response.data.rating == 4
    assert "canary" not in repr(response)


def test_a_refusal_has_its_error_and_fields_and_reading_its_data_fails() -> None:
    body = {"error": "validation_failed", "detail": "", "fields": {"rating": ["too big"]}}

    response = _feedback(HTTPStatus.UNPROCESSABLE_ENTITY, body).send({"rating": 6})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert response.fields == ("rating",)
    with pytest.raises(AssertionError, match=r"refused.*422.*validation_failed"):
        _ = response.data


def test_a_refusal_has_the_apis_message_with_secrets_masked() -> None:
    redactor = Redactor()
    redactor.secret("canary-password")
    body = {"error": "bad_request", "detail": "No canary-password here."}

    response = _feedback(HTTPStatus.BAD_REQUEST, body, redactor).send({"rating": 4})

    assert response.detail.startswith("No ")
    assert response.detail.endswith(" here.")
    assert "canary-password" not in repr(response)


def test_no_cookie_or_credential_header_reaches_a_response() -> None:
    sent = {
        "Set-Cookie": "skyhaul_refresh=canary-cookie",
        "Authentication-Info": "canary-credential",
        "X-Request-ID": "r-1",
    }

    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(HTTPStatus.CONFLICT, json={"error": "conflict"}, headers=sent)

    client = httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(server))
    response = FeedbackApi(HttpTransport(client, FrameworkLog(Redactor()))).delete("f-1")

    assert response.headers["x-request-id"] == "r-1"
    assert "set-cookie" not in response.headers
    assert "authentication-info" not in response.headers
    assert "canary" not in repr(response)


@pytest.mark.parametrize("status", [HTTPStatus.OK, HTTPStatus.UNAUTHORIZED])
def test_the_cookies_a_response_sets_and_clears_are_kept_without_showing_a_value(
    status: int,
) -> None:
    set_cookie = [
        ("Set-Cookie", "skyhaul_refresh=canary-cookie; HttpOnly; Path=/api/v1/auth"),
        ("Set-Cookie", "skyhaul_csrf=; Max-Age=0; Path=/"),
    ]
    body = SIGNED_IN if status == HTTPStatus.OK else {"error": "session_invalid"}

    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body, headers=set_cookie)

    client = httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(server))
    response = AuthApi(HttpTransport(client, FrameworkLog(Redactor()))).login("a@b.c", Secret("x"))

    assert set(response.cookies) == {"skyhaul_refresh"}
    cookie = response.cookies["skyhaul_refresh"]
    assert cookie.value.reveal() == "canary-cookie"
    assert cookie.attributes == {"HttpOnly", "Path=/api/v1/auth"}
    assert response.cleared_cookies == {"skyhaul_csrf"}
    assert "canary" not in repr(response)
    assert "canary" not in repr(response.cookies)


def test_a_success_of_the_wrong_shape_fails_even_when_only_the_status_is_read() -> None:
    with pytest.raises(ValidationError):
        _ = _feedback(HTTPStatus.CREATED, FEEDBACK | {"email": "x"}).send({"rating": 4}).status_code


def test_a_response_without_a_body_is_a_success_without_data() -> None:
    response = _feedback(HTTPStatus.NO_CONTENT).delete("f-1")

    assert response.status_code == HTTPStatus.NO_CONTENT
    with pytest.raises(AssertionError, match=r"without a body.*204"):
        _ = response.data


def test_a_body_where_the_contract_has_none_fails() -> None:
    with pytest.raises(ValidationError):
        _feedback(HTTPStatus.NO_CONTENT, {"unexpected": True}).delete("f-1")


def test_a_null_error_is_no_error_code() -> None:
    assert _feedback(HTTPStatus.CONFLICT, {"error": None}).send({"rating": 4}).error == ""


@pytest.mark.parametrize("status", [HTTPStatus.INTERNAL_SERVER_ERROR, HTTPStatus.BAD_GATEWAY])
def test_a_5xx_raises_because_it_is_a_bug_of_the_server(status: int) -> None:
    with pytest.raises(ServerError):
        _feedback(status, {"error": "internal"}).send({"rating": 4})


def test_a_readiness_503_has_the_checks_as_its_data() -> None:
    checks = {"db": True, "redis": False, "publisher": True}

    response = HealthApi(
        _transport(HTTPStatus.SERVICE_UNAVAILABLE, {"status": "not_ready", "checks": checks})
    ).readiness()

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.data.checks.redis is False


def test_a_503_is_returned() -> None:
    response = _feedback(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "busy"}).send({"rating": 4})
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
