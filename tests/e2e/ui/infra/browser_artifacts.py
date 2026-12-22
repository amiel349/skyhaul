"""Trace, video, screenshot and browser log of one test, kept only if it fails.

Recording starts when a tab opens, after its context signed in. Tracing is started and
stopped for each test rather than in chunks: a later chunk of one tracing run carries the
whole network log of the earlier ones, so a failed test's trace would hold the requests,
tokens and answers of every test that used the shared context before it.

A tab where a password was typed keeps no trace, video or screenshot. A context made for
typing passwords records nothing to begin with; the sentinel covers every other way.
"""

from __future__ import annotations

import secrets
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from tests.e2e.ui.infra.browser_log import BrowserLog
from tests.e2e.ui.infra.sessions import BrowserSession
from tests.infra.artifacts.publishing import TestArtifacts

TYPED_INTO_REASON = (
    "a password was typed in this tab, or that could not be ruled out, and a recording would "
    "show or hold it"
)
MASKED_FIELDS = "input[type=password]"


class TabRecording:
    def __init__(
        self,
        session: BrowserSession,
        tab: str,
        title: str,
        artifacts: TestArtifacts,
        browser_log: BrowserLog,
        workspace: Path,
    ) -> None:
        self._session = session
        self._tab = tab
        self._artifacts = artifacts
        self._browser_log = browser_log
        self._workspace = workspace
        self._page: Page | None = None
        self._tracing = False
        self._no_password_typed = False
        """Recordings are kept only once this is shown: until then they count as unsafe."""
        self._screenshot: bytes | None = None
        if session.recorded:
            session.sentinel.reset()
            session.context.tracing.start(
                screenshots=True, snapshots=True, sources=False, title=title
            )
            self._tracing = True

    def page_opened(self, page: Page) -> None:
        self._page = page
        self._browser_log.watch(page, self._tab)

    def before_close(self, *, keep: bool) -> None:
        """While the page is open: learn whether a password was typed, and take the
        screenshot."""
        if not (keep and self._session.recorded and self._page is not None):
            return
        self._no_password_typed = not self._session.sentinel.password_typed_in(self._page)
        if self._no_password_typed and not self._page.is_closed():
            self._screenshot = self._page.screenshot(
                full_page=True, mask=[self._page.locator(MASKED_FIELDS)]
            )

    def after_close(self, *, keep: bool) -> None:
        """Stop recording; publish after a failure and delete otherwise. Each artifact is
        handled even when another one fails."""
        if not self._session.recorded:
            return
        publish = keep and self._no_password_typed
        failures: list[Exception] = []
        for step in (self._finish_trace, self._finish_video, self._finish_screenshot):
            try:
                step(publish)
            except Exception as exc:
                failures.append(exc)
        if keep and not self._no_password_typed:
            self._artifacts.withhold(f"{self._tab} trace, video and screenshot", TYPED_INTO_REASON)
        if failures:
            raise ExceptionGroup(f"artifacts of the {self._tab} tab were not collected", failures)

    def _finish_trace(self, publish: bool) -> None:
        if not self._tracing:
            return
        self._tracing = False
        raw = self._workspace / f"{secrets.token_hex(8)}.raw.zip" if publish else None
        self._session.context.tracing.stop(path=raw)
        if raw is not None:
            # The cookies the browser holds now, in case one never crossed the trace.
            self._session.register_cookies()
            self._artifacts.trace(f"{self._tab} trace", raw)

    def _finish_video(self, publish: bool) -> None:
        video = self._page.video if self._page is not None else None
        if video is None:
            return
        try:
            if publish:
                copy = self._workspace / f"{secrets.token_hex(8)}.webm"
                try:
                    video.save_as(copy)
                    self._artifacts.picture(f"{self._tab} video", copy.read_bytes(), "webm")
                finally:
                    copy.unlink(missing_ok=True)
        except PlaywrightError as exc:
            self._artifacts.withhold(f"{self._tab} video", f"not saved: {type(exc).__name__}")
        finally:
            video.delete()

    def _finish_screenshot(self, publish: bool) -> None:
        if publish and self._screenshot is not None:
            self._artifacts.picture(f"{self._tab} screenshot", self._screenshot, "png")


class BrowserArtifacts:
    """The recordings of one test's tabs."""

    def __init__(
        self,
        title: str,
        artifacts: TestArtifacts,
        browser_log: BrowserLog,
        workspace: Path,
    ) -> None:
        self._title = title
        self._artifacts = artifacts
        self._browser_log = browser_log
        self._workspace = workspace

    def record(self, session: BrowserSession, tab: str) -> TabRecording:
        """Start recording ``session`` for a tab that is about to open in it."""
        return TabRecording(
            session,
            tab,
            f"{self._title} [{tab}]",
            self._artifacts,
            self._browser_log,
            self._workspace,
        )

    def finish(self, *, keep: bool, withheld: str | None = None) -> None:
        """Attach the browser log of a failed test, or, with ``withheld``, only a note that
        says why it is not: a credential of a visitor may have gone unregistered."""
        if keep and (log := self._browser_log.text()):
            if withheld is None:
                self._artifacts.text("browser log", log)
            else:
                self._artifacts.withhold("browser log", withheld)
