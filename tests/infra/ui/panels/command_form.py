from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.ui.widgets.select import Select


class CommandForm:
    """The form that sends a command to the selected drone. Absent without the permission."""

    def __init__(self, root: Locator) -> None:
        self.root = root

    @property
    def send_button(self) -> Locator:
        return self.root.get_by_role("button", name="Send", exact=True)

    def send(self, command_type: str) -> None:
        """A command without a payload, such as ARM or LAND."""
        Select(self.root.get_by_label("Command", exact=True)).choose(command_type)
        self.send_button.click()
