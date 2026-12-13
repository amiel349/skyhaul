from __future__ import annotations

from playwright.sync_api import Locator, Page


class AppChromeLocators:
    """What every page of the app shares around its content."""

    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def top_bar(self) -> Locator:
        """The one 52 px header row every signed-in page shares."""
        # By test id: the chat drawer has a <header> of its own, which is also a "banner".
        return self._page.get_by_test_id("app-header")

    @property
    def navigation(self) -> Locator:
        return self._page.get_by_role("navigation", name="Main", exact=True)
