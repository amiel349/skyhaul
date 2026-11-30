from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.infra.ui.widgets.chip import Chip


class CommandRow:
    def __init__(self, root: Locator) -> None:
        self.root = root
        self.type = root.get_by_test_id(re.compile(r"^command-type-"))
        self.status = Chip(root.get_by_test_id(re.compile(r"^command-status-")))


class CommandLog:
    """The selected drone's commands, newest first. Absent without the permission."""

    def __init__(self, root: Locator) -> None:
        self.root = root

    @property
    def rows(self) -> Locator:
        return self.root.get_by_test_id(re.compile(r"^command-row-"))

    @property
    def latest(self) -> CommandRow:
        return CommandRow(self.rows.first)
