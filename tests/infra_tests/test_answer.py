"""``method.answer()`` against a fake server: what a test may read of any answer, and what a
failed assert could never print."""

from __future__ import annotations

import httpx
import pytest

from tests.client.domains.drones import DronesApi
from tests.client.domains.sandbox import SandboxApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import ApiError, HttpTransport, ServerError

REFUSAL = {"error": "idempotency_key_reused", "detail": "Canary-detail", "request_id": "r-1"}
LEAKS = {"Set-Cookie": "skyhaul_refresh=CanaryCookie", "X-Request-ID": "r-1"}


def _transport(status: int, body: object) -> HttpTransport:
    def server(_: httpx.Request) -> httpx.Response:
        content = None if body is None else body
        return httpx.Response(status, json=content, headers=LEAKS)

    client = httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(server))
    return HttpTransport(client, FrameworkLog(Redactor()))


def test_an_answer_to_a_refusal_gives_status_headers_and_code_and_its_body_raises() -> None:
    drones = DronesApi(_transport(409, REFUSAL))

    answer = drones.send.answer("d1", "LAND")

    assert (answer.status, answer.error) == (409, "idempotency_key_reused")
    assert answer.headers["x-request-id"] == "r-1"
    assert answer.issued_cookies == {"skyhaul_refresh"}
    assert answer.mentions(Secret("Canary-detail"))
    assert "Canary" not in f"{answer!r} {dict(answer.headers)}"
    with pytest.raises(ApiError):
        _ = answer.body
    with pytest.raises(ApiError):
        drones.send("d1", "LAND")


def test_an_answer_to_a_success_gives_status_headers_and_the_typed_body() -> None:
    page: dict[str, object] = {"items": [], "next_cursor": None}
    drones = DronesApi(_transport(200, page))

    answer = drones.list.answer()

    assert (answer.status, answer.error, answer.headers["x-request-id"]) == (200, "", "r-1")
    assert answer.body.items == ()


def test_a_body_where_the_contract_has_none_fails() -> None:
    drones = DronesApi(_transport(202, {"unexpected": True}))
    sandbox = SandboxApi(_transport(202, {"unexpected": True}))

    with pytest.raises(AssertionError, match="carried a body"):
        sandbox.fault("d1", "NACK_NEXT")
    assert drones.send.answer("d1", "LAND").status == 202


@pytest.mark.parametrize("status", [500, 502])
def test_a_server_failure_raises_even_from_answer(status: int) -> None:
    drones = DronesApi(_transport(status, {"error": "internal", "detail": "", "request_id": "r"}))

    with pytest.raises(ServerError):
        drones.send.answer("d1", "LAND")


def test_a_503_is_returned_by_answer_and_no_simulation_reads_as_none() -> None:
    full = DronesApi(_transport(503, {"error": "busy", "detail": "", "request_id": "r"}))
    none = SandboxApi(_transport(404, {"error": "not_found", "detail": "", "request_id": "r"}))

    assert full.send.answer("d1", "LAND").status == 503
    assert none.current() is None
    assert none.current.answer().status == 404
