"""The browser talks to the web UI's origin and nothing else.

The map asks a public tile service for its background. A test run must not depend on it, send
it anything, or fill the artifacts with its failures, so every other origin is answered
locally: images with one transparent pixel, anything else with an empty response."""

from __future__ import annotations

import base64
import re
from http import HTTPStatus
from typing import Final

from playwright.sync_api import BrowserContext, Route

_PIXEL: Final = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def other_origins(web_url: str) -> re.Pattern[str]:
    """Every http(s) URL that is not on the web UI's origin."""
    return re.compile(rf"^(?!{re.escape(web_url)}(?:/|$))https?://")


def _answer_locally(route: Route) -> None:
    if route.request.resource_type == "image":
        route.fulfill(status=HTTPStatus.OK, content_type="image/png", body=_PIXEL)
    else:
        route.fulfill(status=HTTPStatus.NO_CONTENT)


def stay_on_origin(context: BrowserContext, web_url: str) -> None:
    context.route(other_origins(web_url), _answer_locally)
