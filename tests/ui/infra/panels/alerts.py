from __future__ import annotations

from playwright.sync_api import Locator, expect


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
        """ "Acknowledged by ...", there once somebody acknowledged."""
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
    def toggle(self) -> Locator:
        """The bar of the tray: it folds and opens the rows."""
        return self._root.get_by_test_id("alerts-toggle")

    @property
    def summary(self) -> Locator:
        return self._root.get_by_test_id("alerts-summary").first

    @property
    def rows(self) -> Locator:
        return self._root.get_by_role("list", name="Alerts").get_by_role("listitem")

    def row(self, alert_id: str) -> Locator:
        return self._root.get_by_test_id(f"alert-row-{alert_id}")


class AlertsPanel:
    """The alert tray under the map. It counts every open alert, other tests' included, and
    has no filters: find your alert by its id."""

    def __init__(self, root: Locator) -> None:
        self.locators = AlertsPanelLocators(root)

    def unfold(self) -> None:
        """Show the rows of a folded tray. The tray opens itself for an unacknowledged critical
        alert, and the bar toggles, so the check and the click are one step in the page: a
        stale read cannot fold a tray that opened meanwhile."""
        toggle = self.locators.toggle
        toggle.evaluate("el => { if (el.getAttribute('aria-expanded') === 'false') el.click(); }")
        expect(toggle).to_have_attribute("aria-expanded", "true")

    def row(self, alert_id: str) -> AlertRow:
        self.unfold()
        return AlertRow(self.locators.row(alert_id), alert_id)
