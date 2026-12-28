from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.e2e.ui.infra.widgets.chip import Chip


class FirstActionCardLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def root(self) -> Locator:
        return self._root

    @property
    def send_home(self) -> Locator:
        """The card's one primary button, "Send <drone name> home": it names the selected drone."""
        return self._root.get_by_role("button", name=re.compile(r"^Send .+ home$"))

    @property
    def status(self) -> Locator:
        """After the first command: its status chip (``data-state`` is the enum)."""
        return self._root.get_by_test_id("first-action-status")


class FirstActionCard:
    """The card at the foot of the map that a new visitor sees once per browser, when their
    first simulation is running: the first order, then its result. ``root`` is the card."""

    def __init__(self, root: Locator) -> None:
        self.locators = FirstActionCardLocators(root)
        self.status = Chip(self.locators.status)

    def send_home(self) -> None:
        self.locators.send_home.click()
