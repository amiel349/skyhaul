"""What every API client method returns: the status, the error of a refusal, and the data of a
success, validated against its Pydantic model."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict


@dataclass(frozen=True)
class ApiResponse[T]:
    status_code: int
    headers: Mapping[str, str]
    error: str = ""
    """The API's error code (``validation_failed``), empty on success."""
    fields: tuple[str, ...] = ()
    """The names of the invalid fields of a validation error."""
    _data: T | None = field(default=None, repr=False)  # a failed assert must not print it

    @property
    def data(self) -> T:
        """The model of a successful response. Fails the test when the request was refused."""
        assert self._data is not None, f"no data: {self.status_code} {self.error} {self.fields}"
        return self._data


class NoContent(BaseModel):
    """The model of a response without a body (204)."""

    model_config = ConfigDict(extra="forbid")


def parse[T: BaseModel](
    status_code: int, headers: Mapping[str, str], body: Any, model: type[T]
) -> ApiResponse[T]:
    """``body`` is the decoded JSON, None when the response had none."""
    content = body or {}
    if 200 <= status_code < 300:
        return ApiResponse(status_code, headers, _data=model.model_validate(content))
    return ApiResponse(
        status_code,
        headers,
        error=content.get("error") or "",
        fields=tuple(content.get("fields") or ()),
    )
