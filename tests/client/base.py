"""The base of every API domain client, over a real HTTP transport: the API layer, E2E API and
the UI suite's setup share it (ADR 0028). A call names a ``Route`` of ``tests/client/routes.py``,
never a path."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Concatenate, overload
from urllib.parse import urlencode

from pydantic import BaseModel

from tests.client.answer import Answer, Request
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
        success: frozenset[int] = SUCCESS,
        **params: str,
    ) -> ApiResponse[T]:
        """Send the request and parse the response. ``params`` fill the route's path.
        ``success`` are the statuses whose body is the ``model``."""
        target = _target(route, query, params)
        return self._transport.call(
            route.method, target, model, body=body, headers=headers, success=success
        )

    def _answer[T](self, request: Request[T]) -> Answer[T]:
        route = request.route
        return self._transport.answer(
            route.method,
            _target(route, request.query, request.params),
            success=request.success,
            read=request.read,
            body=request.body,
            headers=request.headers,
            secret_headers=request.secret_headers,
            none_on=request.none_on,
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


def _target(route: Route, query: Mapping[str, str | int] | None, params: Mapping[str, str]) -> str:
    target = route.target(**params)
    return target + "?" + urlencode(query) if query else target


class Operation[**P, T]:
    """A domain method bound to its client: ``drones.send(...)`` gives the result and raises on
    a refusal, ``drones.send.answer(...)`` gives the HTTP answer."""

    def __init__(self, api: ApiBase, describe: Callable[P, Request[T]]) -> None:
        self._api = api
        self._describe = describe

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> T:
        return self.answer(*args, **kwargs).body

    def answer(self, *args: P.args, **kwargs: P.kwargs) -> Answer[T]:
        return self._api._answer(self._describe(*args, **kwargs))


class operation[A: ApiBase, **P, T]:
    """Makes a method that only describes its request into an ``Operation``."""

    def __init__(self, describe: Callable[Concatenate[A, P], Request[T]]) -> None:
        self._describe = describe
        self.__doc__ = describe.__doc__

    @overload
    def __get__(self, api: None, owner: type[A]) -> operation[A, P, T]: ...
    @overload
    def __get__(self, api: A, owner: type[A]) -> Operation[P, T]: ...
    def __get__(self, api: A | None, owner: type[A]) -> operation[A, P, T] | Operation[P, T]:
        if api is None:
            return self

        def describe(*args: P.args, **kwargs: P.kwargs) -> Request[T]:
            return self._describe(api, *args, **kwargs)

        return Operation(api, describe)


def nothing(body: Any) -> None:
    """For an answer that must have no body."""
    if body is not None:
        raise AssertionError("the answer carried a body where the contract has none")
