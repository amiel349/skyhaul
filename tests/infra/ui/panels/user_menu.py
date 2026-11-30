from __future__ import annotations

import re

from playwright.sync_api import Locator


class UserMenuLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def identity(self) -> Locator:
        """The signed-in user's email and role, as the top bar shows them."""
        return self._root.get_by_test_id("user-identity")

    @property
    def menu_button(self) -> Locator:
        return self._root.get_by_role("button", name=re.compile(r"^Account menu for "))

    @property
    def log_out(self) -> Locator:
        return self._root.get_by_role("menuitem", name="Log out", exact=True)


class UserMenu:
    """Who is signed in, and the way out. ``root`` is the page's top bar."""

    def __init__(self, root: Locator) -> None:
        self.locators = UserMenuLocators(root)

    def sign_out(self) -> None:
        self.locators.menu_button.click()
        self.locators.log_out.click()
