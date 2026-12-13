"""One Chromium per worker, started when a test first needs a page.

The framework starts it itself instead of using pytest-playwright's ``browser`` fixture: a
test that only calls the API must never start a browser, and the plugin's fixtures would add
a ``[chromium]`` suffix to the id of every test that can reach them."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Playwright, sync_playwright


def _start_playwright() -> Playwright:
    return sync_playwright().start()


def playwright_with_temp_files_in(
    folder: Path, start: Callable[[], Playwright] = _start_playwright
) -> Callable[[], Playwright]:
    """Starts Playwright with ``folder`` as the temporary directory of its driver. The
    driver puts there what it records before anyone has checked it (traces in progress,
    video artifacts) and the browser's profile. The driver reads ``TMPDIR`` from the
    environment it is started with, so this process's own is restored right after."""

    def started() -> Playwright:
        folder.mkdir(mode=0o700, exist_ok=True)
        previous = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = str(folder)
        try:
            return start()
        finally:
            if previous is None:
                del os.environ["TMPDIR"]
            else:
                os.environ["TMPDIR"] = previous

    return started


class BrowserHost:
    def __init__(
        self,
        launch_options: Mapping[str, Any],
        start: Callable[[], Playwright] = _start_playwright,
    ) -> None:
        """``launch_options`` carry ``--headed`` and ``--slowmo``."""
        self._launch_options = dict(launch_options)
        self._start = start
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    def browser(self) -> Browser:
        """The worker's browser: started on first use, and again if it died."""
        if self._browser is None or not self._browser.is_connected():
            if self._playwright is None:
                self._playwright = self._start()
            self._browser = self._playwright.chromium.launch(**self._launch_options)
        return self._browser

    def close(self) -> None:
        browser, self._browser = self._browser, None
        playwright, self._playwright = self._playwright, None
        try:
            if browser is not None:
                browser.close()
        finally:
            if playwright is not None:
                playwright.stop()
