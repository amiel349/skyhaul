"""``refused`` accepts exactly the refusal it names, and nothing else."""

from __future__ import annotations

from http import HTTPStatus

import pytest

from tests.client.refusal import refused
from tests.client.transport import ApiError, ServerError


def _raise(status: int, code: str, kind: type[ApiError] = ApiError) -> None:
    raise kind("GET", "/x", status, code, "why", "c-1", {"retry-after": "3"})


def test_the_named_refusal_passes_and_the_error_is_readable_afterwards() -> None:
    with refused(HTTPStatus.FORBIDDEN, "forbidden") as caught:
        _raise(HTTPStatus.FORBIDDEN, "forbidden")

    assert caught.value.headers["retry-after"] == "3"


def test_the_code_is_optional() -> None:
    with refused(HTTPStatus.NOT_FOUND):
        _raise(HTTPStatus.NOT_FOUND, "anything")


@pytest.mark.parametrize(
    ("status", "code", "named"),
    [
        (HTTPStatus.FORBIDDEN, "forbidden", (HTTPStatus.NOT_FOUND, None)),
        (HTTPStatus.FORBIDDEN, "forbidden", (HTTPStatus.FORBIDDEN, "not_found")),
    ],
)
def test_another_status_or_code_fails_the_assertion(
    status: int, code: str, named: tuple[int, str | None]
) -> None:
    with pytest.raises(AssertionError, match="expected"), refused(*named):
        _raise(status, code)


def test_a_call_that_is_not_refused_fails() -> None:
    with pytest.raises(pytest.fail.Exception), refused(HTTPStatus.FORBIDDEN):
        pass


def test_a_server_failure_is_never_a_refusal() -> None:
    with (
        pytest.raises(AssertionError, match="failed instead of refusing"),
        refused(HTTPStatus.INTERNAL_SERVER_ERROR),
    ):
        _raise(HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error", ServerError)
