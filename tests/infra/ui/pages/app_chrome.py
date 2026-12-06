from __future__ import annotations

from playwright.sync_api import Locator, Page


class AppChromeLocators:
    """What every page of the app shares around its content."""

    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def navigation(self) -> Locator:
        return self._page.get_by_role("navigation", name="Main", exact=True)
