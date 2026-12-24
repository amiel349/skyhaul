"""What the API answers before any route's own logic, over HTTP (#24): every error has the
contract's error code and the request id, in the body and the header, and quotes neither the
input nor a credential header; a body over 64 KiB is 413; a request id the API cannot trust is
replaced, not echoed. A fault inside a route (500) and the access log stay unit tests
(``test_errors.py``): no route of the served app fails on purpose."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import pytest

from tests.client import routes
from tests.client.answer import Answer
from tests.client.edge import API_BODY_LIMIT_BYTES, padded_json
from tests.client.redaction import Secret

if TYPE_CHECKING:  # the fixture's type; pytest finds the fixture by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

INPUT = "input-value-that-must-not-leak"
HEADER = "header-value-that-must-not-leak"
# The contract's Error: these fields are required, and no other is allowed.
REQUIRED = frozenset({"error", "detail", "request_id"})
ALLOWED = REQUIRED | {"fields"}


def sent_to_login(
    raw: bytes, content_type: str = "application/json"
) -> Callable[[Skyhaul], Answer[Any]]:
    """``raw`` as the body of a sign-in, a public route, with a credential header the API
    must never quote. The answer is searched for both."""

    def send(skyhaul: Skyhaul) -> Answer[Any]:
        return skyhaul.sessions.anonymous().call(
            routes.LOGIN,
            raw=raw,
            content_type=content_type,
            secret_headers={"Authorization": Secret(f"Bearer {HEADER}")},
        )

    return send


PROBES: list[tuple[Callable[[Skyhaul], Answer[Any]], int, str]] = [
    (lambda skyhaul: skyhaul.edge.unknown_api_route(), 404, "not_found"),
    (lambda skyhaul: skyhaul.edge.liveness_with_a_wrong_method(), 405, "method_not_allowed"),
    (sent_to_login(b'{"x": "' + INPUT.encode()), 400, "bad_request"),
    (sent_to_login(INPUT.encode(), "text/plain"), 415, "unsupported_media_type"),
    (sent_to_login(padded_json({"x": INPUT}, API_BODY_LIMIT_BYTES + 1)), 413, "payload_too_large"),
]


@pytest.mark.parametrize(
    ("probe", "status", "error"),
    PROBES,
    ids=["missing", "wrong-method", "malformed-json", "wrong-content-type", "too-large"],
)
def test_an_error_has_its_code_and_the_request_id_and_quotes_nothing_it_was_sent(
    skyhaul: Skyhaul, probe: Callable[[Skyhaul], Answer[Any]], status: int, error: str
) -> None:
    answer = probe(skyhaul)

    assert (answer.status, answer.media_type, answer.error) == (status, "application/json", error)
    assert answer.body_request_id == answer.headers["x-request-id"] == answer.sent_request_id
    assert not answer.mentions(INPUT)
    assert not answer.mentions(HEADER)
    assert REQUIRED <= answer.keys <= ALLOWED, f"not the contract's Error shape: {answer.keys}"


@pytest.mark.parametrize(
    "sent", [None, "not-a-uuid", "x" * 200], ids=["none", "not-a-uuid", "long"]
)
def test_a_missing_or_invalid_request_id_is_replaced_not_echoed(
    skyhaul: Skyhaul, sent: str | None
) -> None:
    answer = skyhaul.edge.unknown_api_route_with_request_id(sent)

    generated = answer.headers["x-request-id"]
    assert generated != sent
    assert str(uuid.UUID(generated)) == generated
    assert answer.body_request_id == generated
