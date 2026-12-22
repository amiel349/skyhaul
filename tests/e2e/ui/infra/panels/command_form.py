from __future__ import annotations

import re
from collections.abc import Mapping

from playwright.sync_api import Locator

from tests.e2e.ui.infra.widgets.select import Select


class CommandFormLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def more_commands(self) -> Locator:
        """The fold that holds the full list of commands."""
        return self._root.get_by_test_id("command-more-toggle")

    @property
    def command(self) -> Locator:
        return self._root.get_by_label("Command", exact=True)

    def field(self, name: str) -> Locator:
        """A payload input, by the field's name in the contract: its label holds a unit."""
        return self._root.get_by_test_id(f"command-field-{name}")

    @property
    def send_button(self) -> Locator:
        return self._root.get_by_role(
            "button", name=re.compile(r"^(Send .+|Arm, take off and go)$")
        )


class CommandForm:
    """The form that sends a command to the selected drone."""

    def __init__(self, root: Locator) -> None:
        self.locators = CommandFormLocators(root)

    def fill_payload(self, payload: Mapping[str, float]) -> None:
        for name, value in payload.items():
            self.locators.field(name).fill(str(value))

    def send(self, command_type: str, payload: Mapping[str, float] | None = None) -> None:
        """Waits until the form offers the command, which follows the drone's live state."""
        # The type first: changing it empties the fields. The full list is under More commands.
        if self.locators.more_commands.get_attribute("aria-expanded") == "false":
            self.locators.more_commands.click()
        Select(self.locators.command).choose(command_type)
        self.fill_payload(payload or {})
        self.locators.send_button.click()
