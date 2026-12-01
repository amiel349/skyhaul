from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.infra.ui.widgets.chip import Chip


class CommandRowLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def type(self) -> Locator:
        return self._root.get_by_test_id(re.compile(r"^command-type-"))

    @property
    def status(self) -> Locator:
        return self._root.get_by_test_id(re.compile(r"^command-status-"))

    @property
    def nack_reason(self) -> Locator:
        """Why the drone refused it: there on a NACKED command only."""
        return self._root.get_by_test_id(re.compile(r"^command-nack-reason-"))


class CommandRow:
    def __init__(self, root: Locator) -> None:
        self.locators = CommandRowLocators(root)
        self.status = Chip(self.locators.status)


class CommandLogLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def rows(self) -> Locator:
        return self._root.get_by_test_id(re.compile(r"^command-row-"))

    @property
    def latest_row(self) -> Locator:
        return self.rows.first

    def row(self, command_id: str) -> Locator:
        return self._root.get_by_test_id(f"command-row-{command_id}")


class CommandLog:
    """The selected drone's commands, newest first."""

    def __init__(self, root: Locator) -> None:
        self.locators = CommandLogLocators(root)

    @property
    def latest(self) -> CommandRow:
        return CommandRow(self.locators.latest_row)

    def row(self, command_id: str) -> CommandRow:
        """The command by the id the API gave it: a drone's log holds others too."""
        return CommandRow(self.locators.row(command_id))
