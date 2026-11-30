from __future__ import annotations

from collections.abc import Mapping

from playwright.sync_api import Locator

from tests.infra.ui.widgets.select import Select


class CommandFormLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def command(self) -> Locator:
        return self._root.get_by_label("Command", exact=True)

    def field(self, name: str) -> Locator:
        """A payload input, by the field's name in the contract: its label holds a unit."""
        return self._root.get_by_test_id(f"command-field-{name}")

    @property
    def send_button(self) -> Locator:
        return self._root.get_by_role("button", name="Send", exact=True)


class CommandForm:
    """The form that sends a command to the selected drone."""

    def __init__(self, root: Locator) -> None:
        self.locators = CommandFormLocators(root)

    def send(self, command_type: str, payload: Mapping[str, float] | None = None) -> None:
        """Waits until the form offers the command, which follows the drone's live state."""
        # The type first: changing it empties the fields.
        Select(self.locators.command).choose(command_type)
        for name, value in (payload or {}).items():
            self.locators.field(name).fill(str(value))
        self.locators.send_button.click()
