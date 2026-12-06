from __future__ import annotations

from playwright.sync_api import Locator


class AppNavLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def link(self, label: str) -> Locator:
        return self._root.get_by_role("link", name=label, exact=True)


class AppNav:
    """The top bar's links between the full pages. ``root`` is the page's main navigation."""

    def __init__(self, root: Locator) -> None:
        self.locators = AppNavLocators(root)

    def open(self, label: str) -> None:
        """Follow the link. The page it leads to is for the test to wait for."""
        self.locators.link(label).click()
