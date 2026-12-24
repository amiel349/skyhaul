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
from http.cookies import CookieError, SimpleCookie
from typing import Any, Final, Protocol

import httpx
from pydantic import BaseModel

from tests.client.answer import Answer
from tests.client.contract import ApiContract, api_contract
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Secret
from tests.client.response import ApiResponse

SERVICE_UNAVAILABLE: Final = 503
SUCCESS: Final = frozenset(range(200, 300))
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
        cleared_cookies: frozenset[str] = frozenset(),
        issued_cookies: frozenset[str] = frozenset(),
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
        self.cleared_cookies = cleared_cookies
        """The names of the cookies the answer cleared (an empty value with ``Max-Age=0``): a
        name only, never a value."""
        self.issued_cookies = issued_cookies
        """The names of the cookies the answer set with a value: a name only, never the value."""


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
        success: frozenset[int] = SUCCESS,
    ) -> ApiResponse[T]:
        """One request, its response parsed whatever the status. Only a 5xx raises (a
        documented 503 does not): it is a bug of the server, never what a test expects."""
        done = self._exchange(method, path, expect=success, body=body, headers=headers)
        status, safe_headers = done.response.status_code, self._safe_headers(done.response)
        refusal = done.failure
        if refusal is None:
            return ApiResponse(status, safe_headers, _data=model.model_validate(done.data or {}))
        if isinstance(refusal, ServerError) and status != SERVICE_UNAVAILABLE:
            raise refusal
        return ApiResponse(
            status, safe_headers, refusal.code, detail=refusal.detail, fields=refusal.fields
        )

    def answer[T](
        self,
        method: str,
        path: str,
        *,
        success: frozenset[int],
        read: Callable[[Any], T],
        body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        secret_headers: Mapping[str, Secret] | None = None,
        none_on: frozenset[int] = frozenset(),
    ) -> Answer[T]:
        """One request whose HTTP answer the caller looks at. A refusal is returned, not
        raised; its ``body`` raises. A 5xx other than a documented 503 raises ``ServerError``
        here: it is a bug of the server, and an assert on the status would let a rerun hide
        it."""
        done = self._exchange(
            method,
            path,
            expect=success | none_on,
            body=body,
            headers=headers,
            secret_headers=secret_headers,
        )
        failure = done.failure
        if isinstance(failure, ServerError) and failure.status != SERVICE_UNAVAILABLE:
            raise failure

        def result() -> T:
            data = done.checked()
            if done.response.status_code in none_on:
                return read(None)
            return read(data)

        return Answer(
            status=done.response.status_code,
            headers=self._safe_headers(done.response),
            error="" if failure is None else failure.code,
            fields=() if failure is None else failure.fields,
            issued_cookies=_issued(done.response),
            cleared_cookies=_cleared(done.response),
            _text=Secret(done.response.text),
            _result=result,
        )

    def request_keeping_cookies(
        self,
        method: str,
        path: str,
        *,
        expect: int | tuple[int, ...],
        cookie_names: Collection[str],
        body: Mapping[str, object] | None = None,
        secret_headers: Mapping[str, Secret] | None = None,
    ) -> CookieAnswer:
        """``request``, and also what the answer does with the named cookies: their values, as
        secrets (the caller registers them with the redactor), and their attributes. The
        transport still keeps no cookie: a session of cookies is the caller's, to present
        itself."""
        done = self._exchange(
            method, path, expect=_statuses(expect), body=body, secret_headers=secret_headers
        )
        return CookieAnswer(
            done.checked(),
            _cookies_set(done.response, cookie_names),
            _attributes(done.response, cookie_names),
            _cleared(done.response),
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
            error_type = ServerError if response.status_code >= 500 else ApiError
            unexpected = error_type(
                method,
                path,
                response.status_code,
                code,
                detail,
                correlation_id,
                self._safe_headers(response),
                _field_names(error.get("fields"), self._log),
                _cleared(response),
                _issued(response),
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
    ) -> ProbeAnswer:
        """One request whose answer is the point, whatever its status. Never raises for a
        status. Logs method, URL (no query), status and correlation id only. ``content`` goes
        as it is, with ``content_type``; without content no type is sent. ``secret_headers``
        stay wrapped until the moment of sending, and are never logged. ``watch`` are strings
        the answer must be searched for (``mentioned``), as the body itself is not kept.
        ``request_id`` is sent in place of a new one (an edge probe's invalid id), or none at
        all without ``send_request_id``."""
        correlation_id = self._new_correlation_id() if request_id is None else request_id
        headers = {CORRELATION_HEADER: correlation_id} if send_request_id else {}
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


@dataclass(frozen=True)
class CookieAnswer:
    answer: Any
    cookies: dict[str, Secret]
    """The values of the named cookies the answer set; a name it did not set is missing."""
    attributes: dict[str, frozenset[str]]
    """The attributes of each named cookie the answer set, as sent (``HttpOnly``,
    ``Path=/api/v1/auth``, ``Max-Age=604800``), without the value."""
    cleared: frozenset[str]
    """The names of every cookie the answer cleared (an empty value with ``Max-Age=0``)."""


def _set_cookies(response: httpx.Response) -> list[tuple[str, str, frozenset[str]]]:
    """Each ``Set-Cookie`` header as its name, value and attributes."""
    found = []
    for header in response.headers.get_list("set-cookie"):
        pair, *attributes = (part.strip() for part in header.split(";"))
        name, _, value = pair.partition("=")
        found.append((name, value, frozenset(attribute for attribute in attributes if attribute)))
    return found


def _attributes(response: httpx.Response, names: Collection[str]) -> dict[str, frozenset[str]]:
    return {name: kept for name, _, kept in _set_cookies(response) if name in names}


def _issued(response: httpx.Response) -> frozenset[str]:
    return frozenset(name for name, value, _ in _set_cookies(response) if value)


def _cleared(response: httpx.Response) -> frozenset[str]:
    return frozenset(
        name
        for name, value, attributes in _set_cookies(response)
        if not value and "max-age=0" in {attribute.lower() for attribute in attributes}
    )


def _cookies_set(response: httpx.Response, names: Collection[str]) -> dict[str, Secret]:
    """The named cookies of the answer's ``Set-Cookie`` headers, read from the headers because
    the client's jar drops a ``Secure`` cookie that comes over plain http."""
    found: dict[str, Secret] = {}
    if not names:
        return found
    for header in response.headers.get_list("set-cookie"):
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(header)
        except CookieError:
            continue
        for name in names:
            if name in jar and jar[name].value:
                found[name] = Secret(jar[name].value)
    return found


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
