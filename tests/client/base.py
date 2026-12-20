"""The base of every API domain client: the same shape as the in-process Flask helpers
(services/api/tests/api_support), over a real HTTP transport. A call names a ``Route`` of
``tests/client/routes.py``, never a path."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from tests.client.route import Route
from tests.client.transport import HttpTransport


class ApiBase:
    def __init__(self, transport: HttpTransport) -> None:
        self._transport = transport

    def _send(
        self,
        method: str,
        route: Route,
        body: Mapping[str, object] | None,
        expect: int | tuple[int, ...],
        query: Mapping[str, str | int] | None,
        params: Mapping[str, str],
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        if route.method != method:
            raise ValueError(f"{route.operation_id} is a {route.method} route, not {method}")
        target = route.target(**params)
        if query:
            target += "?" + urlencode(query)
        return self._transport.request(method, target, expect=expect, body=body, headers=headers)

    def _get(
        self,
        route: Route,
        *,
        expect: int | tuple[int, ...] = 200,
        query: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        **params: str,
    ) -> Any:
        return self._send("GET", route, None, expect, query, params, headers)

    def _post(
        self,
        route: Route,
        body: Mapping[str, object] | None = None,
        *,
        expect: int,
        headers: Mapping[str, str] | None = None,
        **params: str,
    ) -> Any:
        """``headers`` are plain request headers a domain method names as parameters
        (``idempotency_key=`` becomes ``Idempotency-Key``)."""
        return self._send("POST", route, body, expect, None, params, headers)

    def _patch(
        self, route: Route, body: Mapping[str, object], *, expect: int = 200, **params: str
    ) -> Any:
        return self._send("PATCH", route, body, expect, None, params)

    def _delete(self, route: Route, *, expect: int | tuple[int, ...] = 204, **params: str) -> Any:
        return self._send("DELETE", route, None, expect, None, params)
