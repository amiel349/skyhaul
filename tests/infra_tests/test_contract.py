"""The check of every answer and live event against the OpenAPI contract, first by itself on the
committed contract, then in the transport and the event listener that every test uses."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tests.client.answer import ANY_SUCCESS, as_sent
from tests.client.contract import ContractError, api_contract
from tests.client.events.listener import EventListener
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import HttpTransport, ServerError, StaticToken
from tests.infra_tests.test_events import FakeSocket

UUID = "0b7f3c1e-5a4d-4c1b-9f2e-6d8a7b9c0d1e"
AT = "2026-12-22T08:00:00.000Z"
DRONE = "ab12-d001"
ALERT: dict[str, Any] = {
    "id": UUID,
    "drone_id": DRONE,
    "code": "LOW_BATTERY",
    "severity": "WARNING",
    "message": "Low battery",
    "value": 19.5,
    "source": "DRONE",
    "raised_at": AT,
    "acknowledged_by": None,
    "acknowledged_at": None,
    "cleared_at": None,
}
ERROR = {"error": "not_found", "detail": "No such alert", "request_id": UUID}
ACK = f"/api/v1/alerts/{UUID}/ack"
CANARY = "".join(["Canary", "Value", "Pw52xR"])


def _without(body: dict[str, Any], name: str) -> dict[str, Any]:
    return {key: value for key, value in body.items() if key != name}


def _check(
    method: str, target: str, status: int, body: object, media: str = "application/json"
) -> None:
    content = b"" if body is None else json.dumps(body).encode()
    api_contract().check_response(method, target, status, media, content)


@pytest.mark.parametrize(
    ("method", "target", "status", "body"),
    [
        ("POST", ACK, 200, ALERT),
        ("GET", "/api/v1/alerts?limit=1", 200, {"items": [ALERT], "next_cursor": None}),
        ("DELETE", f"/api/v1/alerts/{UUID}", 204, None),
        ("POST", ACK, 404, ERROR),
        ("POST", ACK, 500, ERROR),  # a fault: left to the test, as long as it is an Error
        ("GET", "/api/v1/no-such-route", 404, ERROR),
        ("DELETE", "/api/v1/healthz", 405, ERROR),
        ("GET", "/namespaces/x/drones", 200, {"any": "thing"}),  # the simulator's control API
    ],
)
def test_an_answer_of_the_contract_passes(
    method: str, target: str, status: int, body: object
) -> None:
    _check(method, target, status, body)


@pytest.mark.parametrize(
    ("status", "body", "problem"),
    [
        (200, _without(ALERT, "raised_at"), "the body: no raised_at"),
        (200, {**ALERT, "extra": CANARY}, "the body: extra not in the contract"),
        (200, {**ALERT, "value": CANARY}, "value: "),
        (200, {**ALERT, "code": CANARY}, "code: breaks enum"),
        (200, {**ALERT, "raised_at": "2026-12-22T08:00:00"}, "raised_at: breaks format"),
        (200, {**ALERT, "raised_at": "2026-12-22 08:00:00+00:00"}, "raised_at: breaks format"),
        (200, None, "the body is not JSON"),
        (201, ALERT, "the operation does not document this status"),
        (404, _without(ERROR, "error"), "the body: no error"),
        (500, _without(ERROR, "detail"), "the body: no detail"),
    ],
)
def test_an_answer_that_breaks_the_contract_fails_by_name_and_quotes_no_value(
    status: int, body: object, problem: str
) -> None:
    with pytest.raises(ContractError) as raised:
        _check("POST", ACK, status, body)

    assert str(raised.value).startswith(f"POST {ACK} -> {status}: {problem}")
    assert CANARY not in str(raised.value)


def test_a_mistake_inside_a_page_is_named_by_its_place() -> None:
    page = {"items": [ALERT, _without(ALERT, "raised_at")], "next_cursor": None}

    with pytest.raises(ContractError, match=r"items\.1: no raised_at"):
        _check("GET", "/api/v1/alerts", 200, page)


@pytest.mark.parametrize(
    ("method", "target", "status", "body", "media", "problem"),
    [
        ("DELETE", f"/api/v1/alerts/{UUID}", 204, {}, "application/json", "a body where"),
        ("POST", ACK, 200, ALERT, "text/html; charset=utf-8", "the body is text/html"),
        ("GET", "/api/v1/no-such-route", 200, {}, "application/json", "no such operation"),
        ("GET", "/api/v1/no-such-route", 404, {}, "application/json", "the body: no "),
        ("POST", "/api/v1/copilot/messages", 200, {}, "application/json", "the body: "),
    ],
)
def test_a_body_a_type_or_a_path_the_contract_does_not_have_fails(
    method: str, target: str, status: int, body: object, media: str, problem: str
) -> None:
    with pytest.raises(ContractError, match=problem):
        _check(method, target, status, body, media)


def test_a_fixed_path_is_not_taken_for_one_with_a_parameter() -> None:
    """``POST /alerts/remove`` and ``POST /alerts/{alert_id}/ack`` are two operations."""
    preview = {"matched": 1, "dry_run": True}

    with pytest.raises(ContractError):
        _check("POST", "/api/v1/alerts/remove", 200, {**preview, "extra": 1})
    with pytest.raises(ContractError, match="does not document"):
        _check("DELETE", "/api/v1/alerts/remove", 202, None)


@pytest.mark.parametrize(
    ("name", "data", "problem"),
    [
        ("alert.raised", _without(ALERT, "raised_at"), "the body: no raised_at"),
        ("alert.lifted", ALERT, "the contract has no such event"),
        ("mission.removed", {"id": UUID}, "the body: no drone_id"),
    ],
)
def test_an_event_that_breaks_the_contract_fails(
    name: str, data: dict[str, Any], problem: str
) -> None:
    api_contract().check_event("alert.raised", ALERT)

    with pytest.raises(ContractError, match=f"event {name}: {problem}"):
        api_contract().check_event(name, data)


# --- where every test meets it ---------------------------------------------------------------


@pytest.fixture
def log() -> FrameworkLog:
    return FrameworkLog(Redactor())


def _transport(log: FrameworkLog, status: int, body: object) -> HttpTransport:
    server = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
    client = httpx.Client(base_url="http://stack.test", transport=server)
    return HttpTransport(client, log, contract=api_contract())


def test_a_request_and_an_answer_check_the_contract_whatever_they_expect(log: FrameworkLog) -> None:
    dropped = _transport(log, 200, _without(ALERT, "raised_at"))
    refused = _transport(log, 409, ERROR)

    with pytest.raises(ContractError, match="no raised_at"):
        dropped.request("POST", ACK, expect=200)
    with pytest.raises(ContractError, match="no raised_at"):
        dropped.answer("POST", ACK, success=ANY_SUCCESS, read=as_sent)
    with pytest.raises(ContractError, match="does not document"):  # not an ApiError
        refused.request("POST", ACK, expect=200)


def test_a_fault_of_the_server_stays_a_server_error(log: FrameworkLog) -> None:
    with pytest.raises(ServerError):
        _transport(log, 500, ERROR).request("POST", ACK, expect=200)


def _listener(socket: FakeSocket) -> EventListener:
    redactor = Redactor()
    listener = EventListener(
        socket,
        "http://stack.test",
        StaticToken(Secret("token")),
        [DRONE],
        log=FrameworkLog(redactor),
        redact=redactor.redact,
        timeout=0.01,
        connect_timeout=1,
        contract=api_contract(),
    )
    listener.connect()
    return listener


def test_a_broken_event_fails_the_wait_the_count_and_the_close() -> None:
    socket = FakeSocket()
    listener = _listener(socket)

    socket.push("alert.raised", **_without(ALERT, "raised_at"))

    with pytest.raises(ContractError, match="no raised_at"):
        listener.wait_for("alert.raised", DRONE, lambda _: True, description="the alert")
    with pytest.raises(ContractError, match="no raised_at"):
        listener.arrived("alert.raised", DRONE)
    with pytest.raises(ContractError, match="no raised_at"):
        listener.received("alert.raised")
    with pytest.raises(ContractError, match="no raised_at"):
        listener.close()


def test_a_broken_event_of_another_tests_drone_is_not_this_tests_failure() -> None:
    socket = FakeSocket()
    listener = _listener(socket)

    socket.push("alert.raised", "zz99-d001")

    listener.close()
