"""Probes of the deployed HTTP edge: what the API's own listener and the web origin's proxy
(nginx) do with a request, before and after the Flask app.

Each probe has one fixed route. A test never names an origin, a URL or a header: the framework
picks the origin, signs the request, builds the body and sets the deadline (the client's).
What comes back is an ``Answer``, whatever its status.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Final

import httpx

from tests.client.actor import Actor
from tests.client.answer import ANY_SUCCESS, Answer, as_sent
from tests.client.framework_log import FrameworkLog
from tests.client.routes import REMOVE_ALERTS, SEND_COPILOT_MESSAGE
from tests.client.transport import HttpTransport

API_BODY_LIMIT_BYTES: Final = 64 * 1024
"""The API refuses a body larger than this (``MAX_BODY_BYTES``)."""

RESERVED_MISSING_PATH: Final = "/api/v1/e2e-no-such-route"
"""Under the proxied prefix, and never a route of the API."""


def padded_json(body: dict[str, object], size: int) -> bytes:
    """``body`` as compact JSON followed by spaces, ``size`` bytes in all. The padding is
    legal JSON whitespace, so the body stays valid and only its length is wrong."""
    encoded = json.dumps(body, separators=(",", ":")).encode()
    if len(encoded) > size:
        raise ValueError(f"the body is {len(encoded)} bytes, more than the {size} asked for")
    return encoded + b" " * (size - len(encoded))


def _probe(
    transport: HttpTransport,
    method: str,
    path: str,
    *,
    content: bytes | None = None,
    request_id: str | None = None,
    send_request_id: bool = True,
) -> Answer[Any]:
    return transport.answer(
        method,
        path,
        success=ANY_SUCCESS,
        read=as_sent,
        content=content,
        request_id=request_id,
        send_request_id=send_request_id,
    )


class EdgeProbes:
    def __init__(
        self, api_origin: httpx.Client, web_origin: httpx.Client, log: FrameworkLog
    ) -> None:
        """Each client carries its origin and the request deadline."""
        self._api = api_origin
        self._web = web_origin
        self._log = log

    def public_liveness(self) -> Answer[Any]:
        """Anonymous ``GET /healthz`` at the API origin."""
        return _probe(HttpTransport(self._api, self._log), "GET", "/healthz")

    def unknown_api_route(self) -> Answer[Any]:
        """Anonymous GET of a path that is not a route, at the API's own listener."""
        return _probe(HttpTransport(self._api, self._log), "GET", RESERVED_MISSING_PATH)

    def unknown_api_route_with_request_id(self, request_id: str | None) -> Answer[Any]:
        """As ``unknown_api_route``, sending ``request_id`` as the request id, or none at all
        for ``None``: what the API does with an id it must not trust."""
        transport = HttpTransport(self._api, self._log)
        if request_id is None:
            return _probe(transport, "GET", RESERVED_MISSING_PATH, send_request_id=False)
        return _probe(transport, "GET", RESERVED_MISSING_PATH, request_id=request_id)

    def liveness_with_a_wrong_method(self) -> Answer[Any]:
        """Anonymous ``DELETE /healthz`` at the API origin: the path exists, the method not."""
        return _probe(HttpTransport(self._api, self._log), "DELETE", "/healthz")

    def web_app_page(self) -> Answer[Any]:
        """Anonymous ``GET /`` at the web origin: the page that boots the app."""
        return _probe(HttpTransport(self._web, self._log), "GET", "/")

    def unknown_proxied_route(self) -> Answer[Any]:
        """Anonymous GET of a path that is not a route, through the web origin's proxy."""
        return _probe(HttpTransport(self._web, self._log), "GET", RESERVED_MISSING_PATH)

    def chat_message(self, actor: Actor) -> Answer[Any]:
        transport = HttpTransport(self._web, self._log, token=actor.token)
        return _probe(transport, "POST", SEND_COPILOT_MESSAGE.target(), content=b'{"text":"Hello"}')

    def oversized_alert_preview(self, actor: Actor) -> Answer[Any]:
        """A valid dry-run alert removal, one byte over the API's body limit, through the web
        origin as ``actor``. The filter names a drone that does not exist, and a dry
        run removes nothing in any case."""
        body = {"filter": {"drone_id": f"edge-{uuid.uuid4().hex[:12]}"}, "dry_run": True}
        content = padded_json(body, API_BODY_LIMIT_BYTES + 1)
        transport = HttpTransport(self._web, self._log, token=actor.token)
        return _probe(transport, "POST", REMOVE_ALERTS.target(), content=content)
