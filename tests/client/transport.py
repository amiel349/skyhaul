"""HTTP for every client: authentication, timeouts, a correlation id per request and a
redacted log line per call.

The log has the method, path, status, duration, error code and correlation id. It never has
headers, cookies, tokens or bodies.

Every answer is checked against the OpenAPI contract (``tests/client/contract.py``), whatever
its status and whatever the caller expects.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Final, Protocol

import httpx
from pydantic import BaseModel

from tests.client.contract import ApiContract, api_contract
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Secret
from tests.client.response import ApiResponse, Cookie

SUCCESS: Final = frozenset(range(200, 300))
SERVER_ERRORS: Final = range(500, 600)
CORRELATION_HEADER: Final = "X-Request-ID"
"""The API takes it as the request id and stamps it on the commands the request sends."""


class TransportError(Exception):
    """The request got no usable answer."""


class ApiError(Exception):
    """The answer had another status than the caller expected."""

    def __init__(
        self,
        method: str,
        path: str,
        status: int,
        code: str,
        detail: str,
        correlation_id: str,
        headers: Mapping[str, str] | None = None,
        fields: tuple[str, ...] = (),
    ) -> None:
        super().__init__(
            f"{method} {path} -> {status} {code}: {detail} (correlation_id={correlation_id})"
        )
        self.status = status
        self.code = code
        self.detail = detail
        self.correlation_id = correlation_id
        self.headers: Mapping[str, str] = headers or {}
        """The response headers by lower-case name, without the ones that carry a credential
        (``set-cookie``, ``authorization``, ...); values are redacted."""
        self.fields = fields
        """The names of the invalid fields of a validation refusal (``home.lon``), in the
        answer's order; not their messages, which can quote the input."""


class ServerError(ApiError):
    """A 5xx answer the test did not expect: a bug of the server, never retried (the
    selection plugin's rerun marker excludes it), so a rerun cannot hide it."""


class TokenSource(Protocol):
    def bearer(self) -> Secret: ...


@dataclass(frozen=True)
class StaticToken:
    """A fixed bearer token (the simulator control API)."""

    token: Secret

    def bearer(self) -> Secret:
        return self.token


@dataclass(frozen=True)
class ProbeAnswer:
    """What a probe may know of a response: no cookies or body are kept, and of the headers
    only the request id and the Content-Security-Policy (neither is a secret). Of the body, only
    the error code, the names of its top-level fields and of the invalid fields, and which of
    the strings the probe watched for it contained."""

    status: int
    media_type: str
    error: str
    """The API's error code, empty when the body has none."""
    state: str
    """The ``status`` of a status body (``ok``), empty when it has none."""
    body_request_id: str
    """The ``request_id`` of the JSON error body, empty when it has none."""
    header_request_id: str
    """The ``X-Request-ID`` the server returned."""
    sent_request_id: str
    security_policy: str
    """The ``Content-Security-Policy`` the server returned, empty without one."""
    transport_security: str = ""
    """The ``Strict-Transport-Security`` the server returned, empty without one."""
    cross_origin_grants: frozenset[str] = frozenset()
    """The names of the ``Access-Control-*`` headers the server returned: what it allows
    another origin."""
    allowed_methods: frozenset[str] = frozenset()
    """The methods of the ``Allow`` header, as an answer to ``OPTIONS`` lists them."""
    issued_cookies: frozenset[str] = frozenset()
    """The names of the cookies the answer set with a value: names only, never a value."""
    fields: tuple[str, ...] = ()
    """The names of the invalid fields of a validation refusal, as ``ApiError.fields``."""
    mentioned: frozenset[str] = frozenset()
    """Which of the strings the probe watched for appear anywhere in the body."""
    keys: frozenset[str] = frozenset()
    """The names of the JSON body's top-level fields (its shape, not its values)."""


def _new_correlation_id() -> str:
    return str(uuid.uuid4())


class HttpTransport:
    def __init__(
        self,
        client: httpx.Client,
        log: FrameworkLog,
        *,
        token: TokenSource | None = None,
        new_correlation_id: Callable[[], str] = _new_correlation_id,
        contract: ApiContract | None = None,
    ) -> None:
        """``client`` carries the base URL and the timeout. ``contract`` is the committed one
        unless a test of the framework brings its own."""
        self._client = client
        self._log = log
        self._token = token
        self._new_correlation_id = new_correlation_id
        self._contract = contract or api_contract()

    def request(
        self,
        method: str,
        path: str,
        *,
        expect: int | tuple[int, ...],
        body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        secret_headers: Mapping[str, Secret] | None = None,
    ) -> Any:
        """The decoded JSON answer (None when empty). Raises ``ApiError`` for any status other
        than ``expect``. ``headers`` are plain (an ``Idempotency-Key``); secrets in ``body``
        and ``secret_headers`` stay wrapped until the moment of sending."""
        done = self._exchange(
            method,
            path,
            expect=_statuses(expect),
            body=body,
            headers=headers,
            secret_headers=secret_headers,
        )
        return done.checked()

    def call[T: BaseModel](
        self,
        method: str,
        path: str,
        model: type[T],
        *,
        body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        secret_headers: Mapping[str, Secret] | None = None,
        success: frozenset[int] = SUCCESS,
    ) -> ApiResponse[T]:
        """One request, its response parsed whatever the status. Only a 5xx raises (a
        documented 503 does not): it is a bug of the server, never what a test expects."""
        done = self._exchange(
            method,
            path,
            expect=success,
            body=body,
            headers=headers,
            secret_headers=secret_headers,
        )
        status, refusal = done.response.status_code, done.failure
        if isinstance(refusal, ServerError) and status != HTTPStatus.SERVICE_UNAVAILABLE:
            raise refusal
        without_data = refusal is not None or (
            status == HTTPStatus.NO_CONTENT and done.data is None
        )
        return ApiResponse(
            status_code=status,
            headers=self._safe_headers(done.response),
            error="" if refusal is None else refusal.code,
            detail="" if refusal is None else refusal.detail,
            fields=() if refusal is None else refusal.fields,
            cookies=_cookies(done.response),
            cleared_cookies=_cleared(done.response),
            _data=None if without_data else model.model_validate(done.data or {}),
        )

    def _exchange(
        self,
        method: str,
        path: str,
        *,
        expect: frozenset[int],
        body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        secret_headers: Mapping[str, Secret] | None = None,
    ) -> _Exchange:
        correlation_id = self._new_correlation_id()
        sent = {**(headers or {}), CORRELATION_HEADER: correlation_id}
        sent.update({name: value.reveal() for name, value in (secret_headers or {}).items()})
        if self._token is not None:
            sent["Authorization"] = f"Bearer {self._token.bearer().reveal()}"
        started = time.monotonic()
        try:
            response = self._client.request(
                method,
                path,
                headers=sent,
                json=None if body is None else _revealed(body),
            )
        except httpx.HTTPError as exc:
            failure = type(exc).__name__
            self._record(method, path, correlation_id, started, error=failure)
            # `from None`: httpx's frames hold the headers and the body.
            raise TransportError(
                f"{method} {path} failed: {failure} (correlation_id={correlation_id})"
            ) from None
        finally:
            # Sessions are bearer tokens only; no cookie may carry over to the next request.
            self._client.cookies.clear()
        answer = _decode(response)
        failed = response.status_code not in expect
        error = answer if failed and isinstance(answer, dict) else {}
        named = error.get("error", error.get("code"))
        code = "" if named is None else self._log.redact(str(named))
        self._record(
            method, path, correlation_id, started, status=response.status_code, error=code or None
        )
        self._check_contract(method, path, response)
        unexpected = None
        if failed:
            detail = self._log.redact(str(error.get("detail", error.get("message", ""))))
            error_type = ServerError if response.status_code in SERVER_ERRORS else ApiError
            unexpected = error_type(
                method,
                path,
                response.status_code,
                code,
                detail,
                correlation_id,
                self._safe_headers(response),
                _field_names(error.get("fields"), self._log),
            )
        return _Exchange(response, answer, unexpected)

    def probe(
        self,
        method: str,
        path: str,
        *,
        content: bytes | None = None,
        content_type: str = "application/json",
        secret_headers: Mapping[str, Secret] | None = None,
        watch: Collection[str] = (),
        request_id: str | None = None,
        send_request_id: bool = True,
        headers: Mapping[str, str] | None = None,
    ) -> ProbeAnswer:
        """One request whose answer is the point, whatever its status. Never raises for a
        status. Logs method, URL (no query), status and correlation id only. ``content`` goes
        as it is, with ``content_type``; without content no type is sent. ``secret_headers``
        stay wrapped until the moment of sending, and are never logged. ``watch`` are strings
        the answer must be searched for (``mentioned``), as the body itself is not kept.
        ``request_id`` is sent in place of a new one (an edge probe's invalid id), or none at
        all without ``send_request_id``. ``headers`` are plain ones a browser would send."""
        correlation_id = self._new_correlation_id() if request_id is None else request_id
        plain = headers or {}
        headers = {CORRELATION_HEADER: correlation_id} if send_request_id else {}
        headers.update(plain)
        if not send_request_id:
            correlation_id = ""
        if content is not None:
            headers["Content-Type"] = content_type
        headers.update({name: value.reveal() for name, value in (secret_headers or {}).items()})
        if self._token is not None:
            headers["Authorization"] = f"Bearer {self._token.bearer().reveal()}"
        started = time.monotonic()
        try:
            response = self._client.request(method, path, headers=headers, content=content)
        except httpx.HTTPError as exc:
            failure = type(exc).__name__
            self._record(method, path, correlation_id, started, error=failure)
            raise TransportError(
                f"{method} {path} failed: {failure} (correlation_id={correlation_id})"
            ) from None
        finally:
            self._client.cookies.clear()
        answer = _decode(response)
        fields = answer if isinstance(answer, dict) else {}
        code = fields.get("error", fields.get("code"))
        # A resource may carry an ``error`` field of its own that is null (a sandbox that never
        # failed): that is no error code.
        error = "" if code is None else str(code)
        self._record(
            method, path, correlation_id, started, status=response.status_code, error=error or None
        )
        self._check_contract(method, path, response)
        return ProbeAnswer(
            status=response.status_code,
            media_type=response.headers.get("content-type", "").split(";")[0].strip().lower(),
            error=error,
            state=str(fields.get("status", "")),
            body_request_id=str(fields.get("request_id", "")),
            header_request_id=response.headers.get(CORRELATION_HEADER, ""),
            sent_request_id=correlation_id,
            security_policy=response.headers.get("content-security-policy", ""),
            transport_security=response.headers.get("strict-transport-security", ""),
            cross_origin_grants=frozenset(
                name.lower()
                for name in response.headers
                if name.lower().startswith("access-control-")
            ),
            allowed_methods=frozenset(
                method.strip().upper()
                for method in response.headers.get("allow", "").split(",")
                if method.strip()
            ),
            issued_cookies=_issued(response),
            fields=_field_names(fields.get("fields"), self._log),
            mentioned=frozenset(value for value in watch if value in response.text),
            keys=frozenset(str(name) for name in fields),
        )

    def _check_contract(self, method: str, path: str, response: httpx.Response) -> None:
        self._contract.check_response(
            method,
            path,
            response.status_code,
            response.headers.get("content-type", ""),
            response.content,
        )

    def _safe_headers(self, response: httpx.Response) -> dict[str, str]:
        """Without the headers that carry a credential; every other value is redacted like the
        detail is, so a registered secret is masked whatever header it comes in."""
        return {
            name.lower(): self._log.redact(value)
            for name, value in response.headers.items()
            if name.lower() not in _CREDENTIAL_HEADERS
        }

    def _record(
        self, method: str, path: str, correlation_id: str, started: float, **result: object
    ) -> None:
        self._log.record(
            "http",
            method=method,
            url=str(self._client.base_url.join(path)),
            correlation_id=correlation_id,
            duration_ms=round((time.monotonic() - started) * 1000, 1),
            **result,
        )


@dataclass(frozen=True)
class _Exchange:
    """One sent request and its decoded answer, with the error it is if it was not expected."""

    response: httpx.Response = field(repr=False)
    data: Any = field(repr=False)
    failure: ApiError | None

    def checked(self) -> Any:
        if self.failure is not None:
            raise self.failure
        return self.data


def _statuses(expect: int | tuple[int, ...]) -> frozenset[int]:
    return frozenset((expect,) if isinstance(expect, int) else expect)


def _set_cookies(response: httpx.Response) -> list[tuple[str, str, frozenset[str]]]:
    """Each ``Set-Cookie`` header as its name, value and attributes."""
    found = []
    for header in response.headers.get_list("set-cookie"):
        pair, *attributes = (part.strip() for part in header.split(";"))
        name, _, value = pair.partition("=")
        found.append((name, value, frozenset(attribute for attribute in attributes if attribute)))
    return found


def _issued(response: httpx.Response) -> frozenset[str]:
    return frozenset(name for name, value, _ in _set_cookies(response) if value)


def _cookies(response: httpx.Response) -> dict[str, Cookie]:
    return {
        name: Cookie(Secret(value), attributes)
        for name, value, attributes in _set_cookies(response)
        if value
    }


def _cleared(response: httpx.Response) -> frozenset[str]:
    return frozenset(
        name
        for name, value, attributes in _set_cookies(response)
        if not value and "max-age=0" in {attribute.lower() for attribute in attributes}
    )


_CREDENTIAL_HEADERS: Final = frozenset(
    {"set-cookie", "authorization", "proxy-authenticate", "authentication-info"}
)


def _revealed(body: Mapping[str, object]) -> dict[str, object]:
    return {k: v.reveal() if isinstance(v, Secret) else v for k, v in body.items()}


def _field_names(fields: object, log: FrameworkLog) -> tuple[str, ...]:
    """The keys of an error's ``fields`` object, redacted; nothing when it has none."""
    if not isinstance(fields, dict):
        return ()
    return tuple(log.redact(str(name)) for name in fields)


def _decode(response: httpx.Response) -> Any:
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return None
