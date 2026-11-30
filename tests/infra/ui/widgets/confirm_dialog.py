from __future__ import annotations

from playwright.sync_api import Locator


class ConfirmDialogLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def button(self, label: str) -> Locator:
        return self._root.get_by_role("button", name=label, exact=True)


class ConfirmDialog:
    """The app's modal question (``ConfirmDialog``). A modal lies over the whole page, so the
    page creates it and hands it to the panel that opens it."""

    def __init__(self, root: Locator) -> None:
        self.locators = ConfirmDialogLocators(root)

    def confirm(self, label: str) -> None:
        """Waits until the button is enabled: the app disables it while it counts."""
        self.locators.button(label).click()
