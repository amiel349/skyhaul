from __future__ import annotations

from playwright.sync_api import Locator


class DronePanel:
    """The selected drone's details."""

    def __init__(self, root: Locator) -> None:
        self.root = root

    @property
    def name(self) -> Locator:
        return self.root.get_by_test_id("drone-panel-name")

    @property
    def flight_state(self) -> Locator:
        return self.root.get_by_test_id("drone-panel-flight-state")
