from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.infra.ui.widgets.select import Select


class DataTableLocators:
    """Everything the app's ``DataTable`` draws. ``root`` holds exactly one table: a page's
    main region, or one tab panel of the Logs."""

    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def table(self) -> Locator:
        return self._root.get_by_role("table")

    @property
    def rows(self) -> Locator:
        """Every row shown, in the order of the table."""
        return self._root.get_by_test_id(re.compile(r"^data-table-row-"))

    def row(self, key: str) -> Locator:
        """By the id the API gave the thing in the row."""
        return self._root.get_by_test_id(f"data-table-row-{key}")

    def row_with_text(self, text: str) -> Locator:
        return self.rows.filter(has_text=text)

    def cell(self, column: str, key: str) -> Locator:
        return self._root.get_by_test_id(f"data-table-cell-{column}-{key}")

    def column(self, column: str) -> Locator:
        """The column's cell in every row shown, in the order of the table."""
        return self._root.get_by_test_id(re.compile(rf"^data-table-cell-{column}-"))

    def header(self, column: str) -> Locator:
        return self._root.get_by_test_id(f"data-table-header-{column}")

    def sort_button(self, column: str) -> Locator:
        return self._root.get_by_test_id(f"data-table-sort-{column}")

    def checkbox(self, key: str) -> Locator:
        return self._root.get_by_test_id(f"data-table-select-{key}")

    @property
    def select_all_checkbox(self) -> Locator:
        return self._root.get_by_test_id("data-table-select-all")

    @property
    def selected_count(self) -> Locator:
        return self._root.get_by_test_id("data-table-selected-count")

    @property
    def clear_selection_button(self) -> Locator:
        return self._root.get_by_test_id("data-table-clear")

    @property
    def bulk_actions(self) -> Locator:
        """The bar that holds the page's own bulk buttons, there while rows are selected."""
        return self._root.get_by_test_id("data-table-bulk")

    @property
    def loading(self) -> Locator:
        return self._root.get_by_test_id("data-table-loading")

    @property
    def empty(self) -> Locator:
        """Shown once the table has loaded and nothing matches."""
        return self._root.get_by_test_id("data-table-empty")

    @property
    def error(self) -> Locator:
        return self._root.get_by_test_id("data-table-error")

    @property
    def retry_button(self) -> Locator:
        return self._root.get_by_test_id("data-table-retry")

    @property
    def page_size(self) -> Locator:
        return self._root.get_by_test_id("data-table-page-size")

    @property
    def range(self) -> Locator:
        """ "1-25 of 80" style position text."""
        return self._root.get_by_test_id("data-table-range")

    @property
    def previous_button(self) -> Locator:
        return self._root.get_by_test_id("data-table-previous")

    @property
    def next_button(self) -> Locator:
        return self._root.get_by_test_id("data-table-next")


class DataTable:
    """The app's ``DataTable``, held by composition by every page that shows one. It has
    actions and locators only; what a page does with its rows stays in the page. Other
    tests' rows are in the table too, so narrow it with the page's filters first."""

    def __init__(self, root: Locator) -> None:
        self.locators = DataTableLocators(root)

    def select(self, key: str, *, checked: bool = True) -> None:
        """Check the row's box, or with ``checked=False`` uncheck it."""
        self.locators.checkbox(key).set_checked(checked)

    def select_all(self, *, checked: bool = True) -> None:
        """Check the select-all box, or with ``checked=False`` uncheck it."""
        self.locators.select_all_checkbox.set_checked(checked)

    def clear_selection(self) -> None:
        self.locators.clear_selection_button.click()

    def sort_by(self, column: str) -> None:
        self.locators.sort_button(column).click()

    def next_page(self) -> None:
        self.locators.next_button.click()

    def previous_page(self) -> None:
        self.locators.previous_button.click()

    def show_per_page(self, size: int) -> None:
        Select(self.locators.page_size).choose(str(size))
