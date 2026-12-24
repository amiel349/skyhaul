"""What every API client method returns: the status, the error of a refusal, and the data of a
success, validated against its Pydantic model."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict

from tests.client.redaction import Secret


@dataclass(frozen=True)
class Cookie:
    value: Secret
    attributes: frozenset[str]
    """As the server sent them: ``HttpOnly``, ``Path=/``, ``Max-Age=604800``."""


@dataclass(frozen=True)
class ApiResponse[T]:
    status_code: int
    headers: Mapping[str, str]
    error: str = ""
    """The API's error code (``validation_failed``), empty on success."""
    detail: str = ""
    """The API's message for a person, empty on success."""
    fields: tuple[str, ...] = ()
    """The names of the invalid fields of a validation error."""
    cookies: Mapping[str, Cookie] = field(default_factory=dict, repr=False)
    """The cookies the server set, by name."""
    cleared_cookies: frozenset[str] = field(default=frozenset(), repr=False)
    """The names of the cookies the server told the browser to delete."""
    _data: T | None = field(default=None, repr=False)  # a failed assert must not print it

    @property
    def data(self) -> T:
        """The model of a successful response. Fails the test when the request was refused,
        or answered without a body (204)."""
        assert self._data is not None, f"refused, or a response without a body: {self}"
        return self._data


class NoContent(BaseModel):
    """The model of a response without a body (204)."""

    model_config = ConfigDict(extra="forbid")
