from __future__ import annotations

from playwright.sync_api import Locator


class Select:
    """The app's dropdown (``AppSelect``): a labelled native select."""

    def __init__(self, control: Locator) -> None:
        self.control = control

    def choose(self, value: str) -> None:
        """By option value, which unlike a label does not change with the wording. Waits for
        the option to appear."""
        self.control.select_option(value=value)
