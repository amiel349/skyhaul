from __future__ import annotations

from playwright.sync_api import Locator


class ChipLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def text(self) -> Locator:
        return self._root


class Chip:
    """A status chip (``StatusChip``): the state in words. It has nothing to act on."""

    def __init__(self, root: Locator) -> None:
        self.locators = ChipLocators(root)
