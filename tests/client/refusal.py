"""``with refused(403, "forbidden"):`` asserts that the server refused the call."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from tests.client.transport import ApiError, ServerError


@contextmanager
def refused(status: int, code: str | None = None) -> Iterator[pytest.ExceptionInfo[ApiError]]:
    """The body must raise ``ApiError`` with this status and, when given, this error code. The
    error is ``.value`` of what it yields, for a header or the detail. A 5xx raises
    ``ServerError``, and it is a bug of the server whatever the test expected, so it is never
    accepted here."""
    with pytest.raises(ApiError) as caught:
        yield caught
    error = caught.value
    assert not isinstance(error, ServerError), f"the server failed instead of refusing: {error}"
    assert error.status == status, f"expected {status}, got {error}"
    if code is not None:
        assert error.code == code, f"expected {code!r}, got {error}"
