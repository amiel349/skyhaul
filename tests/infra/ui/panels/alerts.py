from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.select import Select


class AlertRow:
    def __init__(self, root: Locator) -> None:
        self.root = root

    @property
    def message(self) -> Locator:
        return self.root.get_by_test_id(re.compile(r"^alert-message-"))

    @property
    def acknowledged_note(self) -> Locator:
        """ "Acknowledged by ... at ...", there once somebody acknowledged."""
        return self.root.get_by_test_id(re.compile(r"^alert-acked-"))

    @property
    def acknowledge_button(self) -> Locator:
        return self.root.get_by_role("button", name=re.compile(r"^Acknowledge "))

    @property
    def remove_button(self) -> Locator:
        return self.root.get_by_role("button", name=re.compile(r"^Remove "))

    def acknowledge(self) -> None:
        self.acknowledge_button.click()


class AlertsPanel:
    """The alert table. It shows every drone's alerts, other tests' included: filter by your
    drone before you count or remove."""

    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def total(self) -> Locator:
        """The number of alerts in the table; it follows the filters."""
        return self._root.get_by_test_id("alert-badge-count")

    @property
    def rows(self) -> Locator:
        return self._root.get_by_role("list", name="Alerts").get_by_role("listitem")

    @property
    def remove_filtered_button(self) -> Locator:
        return self._root.get_by_role("button", name=re.compile(r"^Remove \d+ filtered alerts?$"))

    def row(self, code: str) -> AlertRow:
        code_shown = self._root.page.get_by_text(code, exact=True)
        return AlertRow(self.rows.filter(has=code_shown))

    def filter_by_drone(self, drone_id: str) -> None:
        Select(self._root.get_by_label("Drone", exact=True)).choose(drone_id)

    def remove_filtered(self) -> None:
        """Remove every alert the filters match, and confirm. Filter by your drone first."""
        self.remove_filtered_button.click()
        ConfirmDialog(self._root.page, "Remove filtered alerts?").confirm("Remove")
