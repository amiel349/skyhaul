"""The HTTP layer against a fake server: what it sends, what it logs, what it raises."""

from __future__ import annotations

import json
from collections.abc import Callable
from http import HTTPStatus

import httpx
import pytest

from tests.client.client import ApiSessions, Credentials
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import ApiError, HttpTransport, StaticToken, TransportError

Handler = Callable[[httpx.Request], httpx.Response]


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Zq81vK"])


@pytest.fixture
def redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def log(redactor: Redactor) -> FrameworkLog:
    return FrameworkLog(redactor)


def _client(handler: Handler) -> httpx.Client:
    return httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(handler))


def test_each_request_is_authenticated_correlated_and_logged_without_secrets(
    log: FrameworkLog,
) -> None:
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        cookie = f"skyhaul_refresh={_canary('Cookie')}"
        return httpx.Response(HTTPStatus.OK, json={"ok": True}, headers={"Set-Cookie": cookie})

    with _client(server) as client:
        token = StaticToken(Secret(_canary("Token")))
        transport = HttpTransport(client, log, token=token)
        body = {"password": Secret(_canary("Password"))}
        transport.request("POST", "/one", expect=HTTPStatus.OK, body=body)
        transport.request("GET", "/two", expect=HTTPStatus.OK)

    first, second = seen
    assert first.headers["Authorization"] == f"Bearer {_canary('Token')}"
    assert json.loads(first.content) == {"password": _canary("Password")}
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]
    assert "cookie" not in second.headers  # nothing carries over between requests
    lines = [json.loads(line) for line in log.text().splitlines()]
    assert [line["correlation_id"] for line in lines] == [r.headers["X-Request-ID"] for r in seen]
    assert (lines[0]["method"], lines[0]["status"]) == ("POST", HTTPStatus.OK)
    assert "Canary" not in log.text()
    assert "uthorization" not in log.text()


def test_a_plain_header_is_sent_but_never_replaces_the_correlation_id(log: FrameworkLog) -> None:
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(HTTPStatus.ACCEPTED, json={})

    with _client(server) as client:
        headers = {"Idempotency-Key": "k-1", "X-Request-ID": "chosen-by-the-caller"}
        HttpTransport(client, log).request(
            "POST", "/one", expect=HTTPStatus.ACCEPTED, body={}, headers=headers
        )

    (request,) = seen
    assert request.headers["Idempotency-Key"] == "k-1"
    assert request.headers["X-Request-ID"] in log.correlation_ids
    assert request.headers["X-Request-ID"] != "chosen-by-the-caller"


def test_an_unexpected_status_names_the_error_and_the_correlation_id(log: FrameworkLog) -> None:
    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            HTTPStatus.CONFLICT, json={"error": "drone_id_taken", "detail": "Taken."}
        )

    with _client(server) as client, pytest.raises(ApiError) as raised:
        HttpTransport(client, log).request("POST", "/drones", expect=HTTPStatus.CREATED, body={})

    assert (raised.value.status, raised.value.code) == (HTTPStatus.CONFLICT, "drone_id_taken")
    assert raised.value.correlation_id in str(raised.value)


def test_a_refusal_carries_the_detail_and_the_headers_but_no_credential(
    log: FrameworkLog, redactor: Redactor
) -> None:
    redactor.register(_canary("Location"))

    def server(_: httpx.Request) -> httpx.Response:
        headers = {
            "Retry-After": "7",
            "Set-Cookie": f"skyhaul_refresh={_canary('Cookie')}",
            "Authentication-Info": _canary("Info"),
            "Location": f"/next?t={_canary('Location')}",
        }
        return httpx.Response(
            HTTPStatus.TOO_MANY_REQUESTS,
            json={"error": "rate_limited", "detail": "Slow."},
            headers=headers,
        )

    with _client(server) as client, pytest.raises(ApiError) as raised:
        HttpTransport(client, log).request("POST", "/auth/login", expect=HTTPStatus.OK, body={})

    assert raised.value.detail == "Slow."
    assert raised.value.headers["retry-after"] == "7"
    assert "set-cookie" not in raised.value.headers
    assert "authentication-info" not in raised.value.headers
    assert "Canary" not in str(raised.value.headers)


def test_a_validation_refusal_names_its_invalid_fields_but_not_their_messages(
    log: FrameworkLog, redactor: Redactor
) -> None:
    redactor.register(_canary("Field"))

    def server(_: httpx.Request) -> httpx.Response:
        fields = {"id": ["Bad id."], "home.lon": [f"Not {_canary('Field')}."]}
        return httpx.Response(
            HTTPStatus.UNPROCESSABLE_ENTITY, json={"error": "validation_failed", "fields": fields}
        )

    with _client(server) as client, pytest.raises(ApiError) as raised:
        HttpTransport(client, log).request("POST", "/drones", expect=HTTPStatus.CREATED, body={})

    assert raised.value.fields == ("id", "home.lon")
    assert "Canary" not in str(raised.value)


def test_a_probe_sends_a_raw_body_with_its_type_and_names_the_cookies_set(
    log: FrameworkLog,
) -> None:
    seen: list[tuple[str, bytes]] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers.get("content-type", ""), request.content))
        set_cookie = [("Set-Cookie", f"skyhaul_refresh={_canary('Probe')}; HttpOnly")]
        return httpx.Response(
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            json={"error": "unsupported_media_type"},
            headers=set_cookie,
        )

    with _client(server) as client:
        answer = HttpTransport(client, log).probe(
            "POST", "/auth/visitor", content=b"x=1", content_type="text/plain"
        )

    assert seen == [("text/plain", b"x=1")]
    assert (answer.status, answer.issued_cookies) == (
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        frozenset({"skyhaul_refresh"}),
    )
    assert "Canary" not in repr(answer)


def test_a_probe_names_the_watched_strings_and_invalid_fields_but_keeps_no_body(
    log: FrameworkLog,
) -> None:
    def server(_: httpx.Request) -> httpx.Response:
        body = {"error": "validation_failed", "detail": "sb1a-d002", "fields": {"id": "taken"}}
        return httpx.Response(HTTPStatus.UNPROCESSABLE_ENTITY, json=body)

    with _client(server) as client:
        answer = HttpTransport(client, log).probe("POST", "/drones", watch=("sb1a", "sb2b"))

    assert answer.mentioned == frozenset({"sb1a"})
    assert answer.fields == ("id",)
    assert answer.keys == frozenset({"error", "detail", "fields"})
    assert "taken" not in repr(answer)


def test_a_probe_reads_no_error_code_from_a_null_error_field(log: FrameworkLog) -> None:
    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(HTTPStatus.OK, json={"state": "RUNNING", "error": None})

    with _client(server) as client:
        answer = HttpTransport(client, log).probe("GET", "/sandbox")

    assert (answer.status, answer.error) == (HTTPStatus.OK, "")


def test_a_refusal_without_fields_names_none(log: FrameworkLog) -> None:
    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            HTTPStatus.NOT_FOUND, json={"error": "not_found", "detail": "No such drone."}
        )

    with _client(server) as client, pytest.raises(ApiError) as raised:
        HttpTransport(client, log).request("GET", "/drones/x", expect=HTTPStatus.OK)

    assert raised.value.fields == ()


@pytest.fixture
def copilot_conflict(redactor: Redactor) -> Handler:
    token = _canary("Copilot")
    redactor.register(token)

    def server(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            HTTPStatus.CONFLICT,
            json={"code": "proposal_changed", "message": f"Things changed. {token}"},
        )

    return server


def test_copilot_error_keeps_the_code_and_redacts_the_message(
    copilot_conflict: Handler, log: FrameworkLog
) -> None:
    with _client(copilot_conflict) as client, pytest.raises(ApiError) as raised:
        HttpTransport(client, log).request(
            "POST", "/api/v1/copilot/proposals/id/confirm", expect=HTTPStatus.OK
        )

    assert raised.value.code == "proposal_changed"
    assert "Things changed." in str(raised.value)
    assert _canary("Copilot") not in str(raised.value)
    assert '"error": "proposal_changed"' in log.text()


def test_a_network_failure_drops_the_library_frames_that_hold_secrets(log: FrameworkLog) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with _client(server) as client, pytest.raises(TransportError) as raised:
        HttpTransport(client, log).request("GET", "/x", expect=HTTPStatus.OK)

    assert raised.value.__suppress_context__
    assert "ConnectTimeout" in str(raised.value)
    assert '"error": "ConnectTimeout"' in log.text()


def test_one_sign_in_serves_every_request_and_the_token_is_registered(
    log: FrameworkLog, redactor: Redactor
) -> None:
    paths: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/api/v1/auth/login":
            user = {"id": "u1", "email": "a@example.com", "role": "admin", "is_active": True}
            return httpx.Response(
                HTTPStatus.OK,
                json={
                    "access_token": _canary("Session"),
                    "token_type": "Bearer",
                    "expires_in": 900,
                    "user": user,
                    "csrf_token": "csrf",
                },
            )
        return httpx.Response(HTTPStatus.NO_CONTENT)

    with _client(server) as client:
        credentials = Credentials("a@example.com", Secret(_canary("Login")))
        api = ApiSessions(client, log, redactor).sign_in(credentials).api
        api.drones.remove("a-d1")
        api.drones.remove("a-d2")

    assert paths.count("/api/v1/auth/login") == 1
    assert redactor.redact(f"leak {_canary('Session')}") != f"leak {_canary('Session')}"
    assert "Canary" not in log.text() + repr(credentials)


@pytest.mark.parametrize("status", [HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT])
def test_a_request_may_accept_either_of_two_statuses(status: int, log: FrameworkLog) -> None:
    with _client(lambda _: httpx.Response(status)) as client:
        HttpTransport(client, log).request(
            "DELETE", "/x", expect=(HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT)
        )


def test_a_status_outside_the_accepted_ones_is_an_error(log: FrameworkLog) -> None:
    with _client(lambda _: httpx.Response(HTTPStatus.OK, json={})) as client:
        transport = HttpTransport(client, log)
        with pytest.raises(ApiError, match="-> 200"):
            transport.request("DELETE", "/x", expect=(HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT))
