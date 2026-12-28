"""What the API answers before any route's own logic, over HTTP (#24): every error has the
contract's error code and the request id, in the body and the header, and quotes neither the
input nor a credential header; a body over 64 KiB is 413; a request id the API cannot trust is
replaced, not echoed; another site's preflight is granted nothing. A fault inside a route (500)
and the access log stay unit tests (``test_errors.py``): no route of the served app fails on
purpose."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from http import HTTPStatus

import pytest
from api_environment.skyhaul import Skyhaul

from tests.client import routes
from tests.client.edge import API_BODY_LIMIT_BYTES, padded_json
from tests.client.redaction import Secret
from tests.client.transport import ProbeAnswer

pytestmark = pytest.mark.integration

INPUT = "input-value-that-must-not-leak"
HEADER = "header-value-that-must-not-leak"
# The contract's Error: these fields are required, and no other is allowed.
REQUIRED = frozenset({"error", "detail", "request_id"})
ALLOWED = REQUIRED | {"fields"}


def sent_to_login(
    raw: bytes, content_type: str = "application/json"
) -> Callable[[Skyhaul], ProbeAnswer]:
    """``raw`` as the body of a sign-in, a public route, with a credential header the API
    must never quote. The answer is searched for both."""

    def send(skyhaul: Skyhaul) -> ProbeAnswer:
        return skyhaul.sessions.anonymous().call(
            routes.LOGIN,
            raw=raw,
            content_type=content_type,
            secret_headers={"Authorization": Secret(f"Bearer {HEADER}")},
            watch=(INPUT, HEADER),
        )

    return send


PROBES: list[tuple[Callable[[Skyhaul], ProbeAnswer], int, str]] = [
    (lambda skyhaul: skyhaul.edge.unknown_api_route(), HTTPStatus.NOT_FOUND, "not_found"),
    (
        lambda skyhaul: skyhaul.edge.liveness_with_a_wrong_method(),
        HTTPStatus.METHOD_NOT_ALLOWED,
        "method_not_allowed",
    ),
    (sent_to_login(b'{"x": "' + INPUT.encode()), HTTPStatus.BAD_REQUEST, "bad_request"),
    (
        sent_to_login(INPUT.encode(), "text/plain"),
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        "unsupported_media_type",
    ),
    (
        sent_to_login(padded_json({"x": INPUT}, API_BODY_LIMIT_BYTES + 1)),
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        "payload_too_large",
    ),
]


@pytest.mark.parametrize(
    ("probe", "status", "error"),
    PROBES,
    ids=["missing", "wrong-method", "malformed-json", "wrong-content-type", "too-large"],
)
def test_an_error_has_its_code_and_the_request_id_and_quotes_nothing_it_was_sent(
    skyhaul: Skyhaul, probe: Callable[[Skyhaul], ProbeAnswer], status: int, error: str
) -> None:
    answer = probe(skyhaul)

    assert (answer.status, answer.media_type, answer.error) == (status, "application/json", error)
    assert answer.body_request_id == answer.header_request_id == answer.sent_request_id
    assert answer.mentioned == frozenset()
    assert REQUIRED <= answer.keys <= ALLOWED, f"not the contract's Error shape: {answer.keys}"


@pytest.mark.parametrize(
    "sent", [None, "not-a-uuid", "x" * 200], ids=["none", "not-a-uuid", "long"]
)
def test_a_missing_or_invalid_request_id_is_replaced_not_echoed(
    skyhaul: Skyhaul, sent: str | None
) -> None:
    answer = skyhaul.edge.unknown_api_route_with_request_id(sent)

    generated = answer.header_request_id
    assert generated != sent
    assert str(uuid.UUID(generated)) == generated
    assert answer.body_request_id == generated


def test_a_page_on_another_site_is_granted_no_cross_origin_access(skyhaul: Skyhaul) -> None:
    # The refresh needs its X-CSRF-Token header, and a custom header from another origin needs
    # this preflight to be granted. The API has no CORS, so it grants nothing (ADR 0018).
    answer = skyhaul.edge.cross_site_preflight_of_refresh()

    # The route answered (Flask's own OPTIONS), so the empty grants are not a missed path.
    assert answer.status == HTTPStatus.OK
    assert "POST" in answer.allowed_methods
    assert answer.cross_origin_grants == frozenset()
