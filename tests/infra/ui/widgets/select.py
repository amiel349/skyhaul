from __future__ import annotations

from playwright.sync_api import Locator


class SelectLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def control(self) -> Locator:
        return self._root


class Select:
    """The app's dropdown (``AppSelect``): a labelled native select."""

    def __init__(self, root: Locator) -> None:
        self.locators = SelectLocators(root)

    def choose(self, value: str) -> None:
        """By option value, which unlike a label does not change with the wording. Waits for
        the option to appear and to be enabled."""
        self.locators.control.select_option(value=value)
