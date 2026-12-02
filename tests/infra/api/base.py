"""The base of every API domain client: the same shape as the in-process Flask helpers
(services/api/tests/api_support), over a real HTTP transport."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tests.infra.api.transport import HttpTransport


class ApiBase:
    prefix = "/api/v1"

    def __init__(self, transport: HttpTransport) -> None:
        self._transport = transport

    def _get(self, path: str, *, expect: int = 200) -> Any:
        return self._transport.request("GET", self.prefix + path, expect=expect)

    def _post(self, path: str, body: Mapping[str, object] | None = None, *, expect: int) -> Any:
        return self._transport.request("POST", self.prefix + path, expect=expect, body=body)

    def _patch(self, path: str, body: Mapping[str, object], *, expect: int = 200) -> Any:
        return self._transport.request("PATCH", self.prefix + path, expect=expect, body=body)

    def _delete(self, path: str, *, expect: int | tuple[int, ...] = 204) -> Any:
        return self._transport.request("DELETE", self.prefix + path, expect=expect)
