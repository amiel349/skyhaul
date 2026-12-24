"""The base of every API domain client, over a real HTTP transport: the API layer, E2E API and
the UI suite's setup share it (ADR 0028). A call names a ``Route`` of ``tests/client/routes.py``,
never a path."""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any
from urllib.parse import urlencode

from pydantic import BaseModel

from tests.client.redaction import Secret
from tests.client.response import ApiResponse
from tests.client.route import Route
from tests.client.transport import SUCCESS, HttpTransport


class ApiBase:
    def __init__(self, transport: HttpTransport) -> None:
        self._transport = transport

    def _call[T: BaseModel](
        self,
        route: Route,
        model: type[T],
        *,
        body: Mapping[str, object] | None = None,
        query: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        secret_headers: Mapping[str, Secret] | None = None,
        success: frozenset[int] = SUCCESS,
        **params: str,
    ) -> ApiResponse[T]:
        """Send the request and parse the response. ``params`` fill the route's path.
        ``success`` are the statuses whose body is the ``model``."""
        target = _target(route, query, params)
        return self._transport.call(
            route.method,
            target,
            model,
            body=body,
            headers=headers,
            secret_headers=secret_headers,
            success=success,
        )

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
        target = _target(route, query, params)
        return self._transport.request(method, target, expect=expect, body=body, headers=headers)

    def _get(
        self,
        route: Route,
        *,
        expect: int | tuple[int, ...] = HTTPStatus.OK,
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
        self,
        route: Route,
        body: Mapping[str, object],
        *,
        expect: int = HTTPStatus.OK,
        **params: str,
    ) -> Any:
        return self._send("PATCH", route, body, expect, None, params)

    def _delete(
        self, route: Route, *, expect: int | tuple[int, ...] = HTTPStatus.NO_CONTENT, **params: str
    ) -> Any:
        return self._send("DELETE", route, None, expect, None, params)


def _target(route: Route, query: Mapping[str, str | int] | None, params: Mapping[str, str]) -> str:
    target = route.target(**params)
    return target + "?" + urlencode(query) if query else target
