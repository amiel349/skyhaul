from __future__ import annotations

from playwright.sync_api import Locator


class BreakSomethingPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def disclosure(self) -> Locator:
        """The fold that holds the faults."""
        return self._root.get_by_test_id("break-disclosure-toggle")

    @property
    def reject_next_command_button(self) -> Locator:
        return self._root.get_by_role("button", name="Reject next command", exact=True)

    @property
    def done(self) -> Locator:
        """What the server answered to a fault that it took: empty until then."""
        return self._root.get_by_test_id("fault-status")

    @property
    def error(self) -> Locator:
        return self._root.get_by_test_id("fault-error")


class BreakSomethingPanel:
    """The fixed faults a visitor may inject into a drone of their own simulation. ``root``
    is the region "Break something", which the selected drone shows."""

    def __init__(self, root: Locator) -> None:
        self.locators = BreakSomethingPanelLocators(root)

    def reject_next_command(self) -> None:
        """The drone refuses the next command it is sent, once, with the reason INJECTED."""
        if self.locators.disclosure.get_attribute("aria-expanded") == "false":
            self.locators.disclosure.click()
        self.locators.reject_next_command_button.click()
