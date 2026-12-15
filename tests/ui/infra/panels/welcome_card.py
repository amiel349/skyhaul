from __future__ import annotations

from playwright.sync_api import Locator


class WelcomeCardLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def root(self) -> Locator:
        return self._root

    @property
    def title(self) -> Locator:
        return self._root.get_by_role("heading", name="Fly a drone fleet", exact=True)

    @property
    def start_button(self) -> Locator:
        return self._root.get_by_role("button", name="Start simulation", exact=True)


class WelcomeCard:
    """What a visitor who has not started a simulation sees over the map, with the rest of the
    page around it: nothing runs until they press Start simulation. ``root`` is the card."""

    def __init__(self, root: Locator) -> None:
        self.locators = WelcomeCardLocators(root)

    def start(self) -> None:
        """Start the visitor's simulation with the defaults: five drones on patrol."""
        self.locators.start_button.click()
