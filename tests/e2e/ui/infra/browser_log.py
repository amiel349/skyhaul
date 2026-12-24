"""What the browser itself reports during a test: console errors, uncaught exceptions,
requests that failed and error answers. Kept on failure.

Every API answer also goes to the framework log with the API's correlation id
(``X-Request-ID``), beside the calls the tests make, so one id finds the service log lines.
Never headers, cookies or bodies.
"""

from __future__ import annotations

from functools import partial
from http import HTTPStatus
from typing import Final

from playwright.sync_api import ConsoleMessage, Page, Request, Response
from playwright.sync_api import Error as PlaywrightError

from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

CORRELATION_RESPONSE_HEADER: Final = "x-request-id"


class BrowserLog:
    def __init__(self, redactor: Redactor, framework_log: FrameworkLog) -> None:
        self._redactor = redactor
        self._framework_log = framework_log
        self._lines: list[str] = []

    def watch(self, page: Page, tab: str) -> None:
        page.on("console", partial(self._console, tab))
        page.on("pageerror", partial(self._page_error, tab))
        page.on("requestfailed", partial(self._request_failed, tab))
        page.on("response", partial(self._response, tab))

    def text(self) -> str:
        # Redacted when read: a secret may have been registered after a line was written.
        return self._redactor.redact("\n".join(self._lines))

    def _add(self, tab: str, line: str) -> None:
        self._lines.append(self._redactor.redact(f"[{tab}] {line}"))

    def _console(self, tab: str, message: ConsoleMessage) -> None:
        if message.type == "error":
            self._add(tab, f"console error: {message.text}")

    def _page_error(self, tab: str, error: PlaywrightError) -> None:
        self._add(tab, f"uncaught exception: {error.name}: {error.message}")

    def _request_failed(self, tab: str, request: Request) -> None:
        self._add(tab, f"request failed: {request.method} {request.url} ({request.failure})")

    def _response(self, tab: str, response: Response) -> None:
        method, url = response.request.method, response.url
        correlation_id = response.headers.get(CORRELATION_RESPONSE_HEADER)
        if "/api/" in url:
            self._framework_log.record(
                "browser_http",
                tab=tab,
                method=method,
                url=url,
                status=response.status,
                correlation_id=correlation_id,
            )
        if response.status >= HTTPStatus.BAD_REQUEST:
            self._add(
                tab,
                f"HTTP {response.status}: {method} {url} (correlation_id={correlation_id})",
            )
