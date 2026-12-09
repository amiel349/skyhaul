from __future__ import annotations

import re

from playwright.sync_api import Locator


class UserMenuLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def identity(self) -> Locator:
        """The signed-in user's email, in the account menu: open it first (``UserMenu.open``)."""
        return self._root.get_by_test_id("user-menu-email")

    @property
    def demo_chip(self) -> Locator:
        """The "Demo" chip the bar shows a visitor instead of an identity."""
        return self._root.get_by_test_id("user-demo-chip")

    @property
    def menu_button(self) -> Locator:
        return self._root.get_by_role("button", name=re.compile(r"^Account menu for "))

    @property
    def sign_out_item(self) -> Locator:
        return self._root.get_by_role("menuitem", name="Sign out", exact=True)


class UserMenu:
    """Who is signed in, and the way out: the top bar's avatar menu. ``root`` is the top bar."""

    def __init__(self, root: Locator) -> None:
        self.locators = UserMenuLocators(root)

    def open(self) -> None:
        """Open the account menu if it is not open: the avatar toggles it."""
        if self.locators.menu_button.get_attribute("aria-expanded") != "true":
            self.locators.menu_button.click()

    def sign_out(self) -> None:
        self.open()
        self.locators.sign_out_item.click()
