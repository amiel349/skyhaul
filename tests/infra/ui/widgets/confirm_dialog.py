from __future__ import annotations

from playwright.sync_api import Locator, Page


class ConfirmDialog:
    """The app's modal question (``ConfirmDialog``), found by its title."""

    def __init__(self, page: Page, title: str) -> None:
        self.root: Locator = page.get_by_role("dialog", name=title, exact=True)

    def confirm(self, label: str) -> None:
        """Waits until the button is enabled: the app disables it while it counts."""
        self.root.get_by_role("button", name=label, exact=True).click()
