from __future__ import annotations

from playwright.sync_api import Locator


class ChipLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def text(self) -> Locator:
        """The chip. Its text is a sentence-case word ("Acked"). The enum it stands for is in
        its ``data-state`` attribute, and that is what a test asserts."""
        return self._root


class Chip:
    """A status chip (``StatusChip``): the state in words. It has nothing to act on."""

    def __init__(self, root: Locator) -> None:
        self.locators = ChipLocators(root)
