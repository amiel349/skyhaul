from __future__ import annotations

from playwright.sync_api import Locator

from tests.e2e.ui.infra.panels.mission_detail import MissionDetail
from tests.e2e.ui.infra.panels.mission_planner import MissionPlanner
from tests.e2e.ui.infra.widgets.confirm_dialog import ConfirmDialog


class MissionRowLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def root(self) -> Locator:
        return self._root


class MissionRow:
    def __init__(self, root: Locator) -> None:
        self.locators = MissionRowLocators(root)

    def open(self) -> None:
        """Turns the panel from the list to this mission."""
        self.locators.root.click()


class MissionsPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def planner(self) -> Locator:
        return self._root.get_by_role("region", name="New mission", exact=True)

    @property
    def detail(self) -> Locator:
        # Its heading holds the drone's name, so there is no fixed accessible name.
        return self._root.get_by_test_id("mission-detail")

    def row(self, mission_id: str) -> Locator:
        return self._root.get_by_test_id(f"mission-row-{mission_id}")


class MissionsPanel:
    """The missions side of the right column: the planner and the list, or one mission."""

    def __init__(self, root: Locator, *, abort_dialog: ConfirmDialog) -> None:
        self.locators = MissionsPanelLocators(root)
        self.planner = MissionPlanner(self.locators.planner)
        self.detail = MissionDetail(self.locators.detail, abort_dialog=abort_dialog)

    def row(self, mission_id: str) -> MissionRow:
        """In the list. It has other tests' missions too: ask for your own by id."""
        return MissionRow(self.locators.row(mission_id))
