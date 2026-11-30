from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.select import Select


class AlertRowLocators:
    def __init__(self, root: Locator, alert_id: str) -> None:
        self._root = root
        self._id = alert_id

    @property
    def root(self) -> Locator:
        return self._root

    @property
    def code(self) -> Locator:
        return self._root.get_by_test_id(f"alert-code-{self._id}")

    @property
    def acknowledged_note(self) -> Locator:
        """ "Acknowledged by ... at ...", there once somebody acknowledged."""
        return self._root.get_by_test_id(f"alert-acked-{self._id}")

    @property
    def acknowledge_button(self) -> Locator:
        return self._root.get_by_test_id(f"alert-ack-{self._id}")


class AlertRow:
    def __init__(self, root: Locator, alert_id: str) -> None:
        self.locators = AlertRowLocators(root, alert_id)

    def acknowledge(self) -> None:
        self.locators.acknowledge_button.click()


class AlertsPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def total(self) -> Locator:
        """The number of alerts in the table; it follows the filters."""
        return self._root.get_by_test_id("alert-badge-count")

    @property
    def rows(self) -> Locator:
        return self._root.get_by_role("list", name="Alerts").get_by_role("listitem")

    def row(self, alert_id: str) -> Locator:
        return self._root.get_by_test_id(f"alert-row-{alert_id}")

    @property
    def drone_filter(self) -> Locator:
        return self._root.get_by_label("Drone", exact=True)

    @property
    def remove_filtered_button(self) -> Locator:
        return self._root.get_by_role("button", name=re.compile(r"^Remove \d+ filtered alerts?$"))


class AlertsPanel:
    """The alert table. It shows every drone's alerts, other tests' included: filter by your
    drone before you count or remove."""

    def __init__(self, root: Locator, *, remove_filtered_dialog: ConfirmDialog) -> None:
        self.locators = AlertsPanelLocators(root)
        self._remove_filtered_dialog = remove_filtered_dialog

    def row(self, alert_id: str) -> AlertRow:
        return AlertRow(self.locators.row(alert_id), alert_id)

    def filter_by_drone(self, drone_id: str) -> None:
        Select(self.locators.drone_filter).choose(drone_id)

    def remove_filtered(self) -> None:
        """Remove every alert the filters match, and confirm. Filter by your drone first."""
        self.locators.remove_filtered_button.click()
        self._remove_filtered_dialog.confirm("Remove")
