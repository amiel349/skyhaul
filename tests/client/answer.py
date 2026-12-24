"""A request as a domain method describes it, and what the server answered.

Secrets: pytest prints the values of a failed ``assert``, so an ``Answer`` holds nothing a
report must not show. Its headers are the safe ones ``ApiError`` also has, cookies are names
only, and the body of a refusal is never available as text.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tests.client.redaction import Secret
from tests.client.route import Route

OK: frozenset[int] = frozenset({200})
ANY_SUCCESS: frozenset[int] = frozenset(range(200, 400))
"""For a request to any route, whose success status no method knows."""


def as_sent(body: Any) -> Any:
    return body


@dataclass(frozen=True)
class Request[T]:
    route: Route
    read: Callable[[Any], T]
    """Turns the decoded body of a successful answer (None when empty) into the result."""
    success: frozenset[int] = OK
    params: Mapping[str, str] = field(default_factory=dict)
    """The route's path parameters."""
    query: Mapping[str, str | int] | None = None
    body: Mapping[str, object] | None = None
    headers: Mapping[str, str] | None = None
    """Plain headers (``Idempotency-Key``)."""
    secret_headers: Mapping[str, Secret] | None = None
    none_on: frozenset[int] = frozenset()
    """Statuses that are not a success but mean "there is none": the result is None."""


@dataclass(frozen=True)
class Answer[T]:
    """What the server answered, whatever the status."""

    status: int
    headers: Mapping[str, str]
    """By lower-case name, without the ones that carry a credential; values are redacted."""
    error: str
    """The API's error code of a refusal, empty on success."""
    fields: tuple[str, ...]
    """The names of the invalid fields of a validation refusal."""
    issued_cookies: frozenset[str]
    cleared_cookies: frozenset[str]
    sent_request_id: str
    """The ``X-Request-ID`` the request carried, empty when it carried none."""
    body_request_id: str
    """The ``request_id`` of a JSON error body, empty when it has none."""
    state: str
    """The ``status`` of a status body (``ok``), empty when it has none."""
    keys: frozenset[str]
    """The names of the JSON body's top-level fields (its shape, not its values)."""
    _text: Secret = field(repr=False)
    _result: Callable[[], T] = field(repr=False)

    @property
    def media_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def body(self) -> T:
        """The typed result. Raises ``ApiError`` when the status is not a success."""
        return self._result()

    def mentions(self, value: str | Secret) -> bool:
        """Whether the raw body contains ``value``. Pass a token or password as its ``Secret``:
        a failed assert prints the argument."""
        plain = value.reveal() if isinstance(value, Secret) else value
        return plain in self._text.reveal()
