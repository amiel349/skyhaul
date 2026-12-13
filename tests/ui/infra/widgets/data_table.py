from __future__ import annotations

import re

from playwright.sync_api import Locator


class DataTableLocators:
    """What the app's ``DataTable`` draws that a journey needs. ``root`` holds exactly one
    table: a page's main region, or one tab panel of the Logs."""

    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def rows(self) -> Locator:
        """Every row shown, in the order of the table."""
        return self._root.get_by_test_id(re.compile(r"^data-table-row-"))

    def row(self, key: str) -> Locator:
        """By the id the API gave the thing in the row."""
        return self._root.get_by_test_id(f"data-table-row-{key}")

    def row_at(self, position: int, key: str) -> Locator:
        """The row of ``key``, only if it is the ``position``-th shown (from 0): it proves
        the order of the table."""
        return self.rows.nth(position).and_(self.row(key))

    def checkbox(self, key: str) -> Locator:
        """A row that cannot be selected (a live mission) keeps its box, with ``aria-disabled``
        and the reason as its description: it is not natively disabled, so a keyboard reaches it."""
        return self._root.get_by_test_id(f"data-table-select-{key}")

    @property
    def empty(self) -> Locator:
        """Shown once the table has loaded and nothing matches."""
        return self._root.get_by_test_id("data-table-empty")


class DataTable:
    """The app's ``DataTable``, held by composition by every page that shows one. It has
    actions and locators only; what a page does with its rows stays in the page. Other
    tests' rows are in the table too, so narrow it with the page's filters first. Add what
    a journey needs (sorting, the pager, select all) when one does."""

    def __init__(self, root: Locator) -> None:
        self.locators = DataTableLocators(root)

    def select(self, key: str, *, checked: bool = True) -> None:
        """Check the row's box, or with ``checked=False`` uncheck it."""
        self.locators.checkbox(key).set_checked(checked)
