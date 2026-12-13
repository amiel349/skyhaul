from __future__ import annotations

from playwright.sync_api import Locator


class DronePanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def details_toggle(self) -> Locator:
        """The fold that holds Armed, the heartbeat and the position."""
        return self._root.get_by_test_id("drone-details-toggle")

    @property
    def armed(self) -> Locator:
        """Yes or No, once the drone's state is known. Under Details."""
        return self._root.get_by_test_id("drone-panel-armed")

    @property
    def last_heartbeat(self) -> Locator:
        """The ``<time>`` of the drone's latest heartbeat. It shows "2 s ago": read its
        ``datetime`` attribute for the moment, to the second. Under Details."""
        return self._root.get_by_test_id("drone-panel-heartbeat")


class DronePanel:
    """What the page shows of the selected drone. ``root`` is the region "Drone". The page
    only reads values here; the drone is selected in the fleet list and commanded through the
    command form."""

    def __init__(self, root: Locator) -> None:
        self.locators = DronePanelLocators(root)

    def show_details(self) -> None:
        """Open Details, which the panel keeps folded."""
        if self.locators.details_toggle.get_attribute("aria-expanded") == "false":
            self.locators.details_toggle.click()
