"""Locators are built in one kind of place: a class whose name ends in ``Locators``. Pages,
panels, widgets and rows hold one and only act. A panel or widget also never reaches the
page through its root. Assertions are for tests, except in a UI object's ``assert_*``
methods. Read from the source, so nothing has to run."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.infra_tests.conftest import REPOSITORY

UI = REPOSITORY / "tests/infra/ui"
BUILDERS = frozenset({"locator", "frame_locator", "filter", "and_", "or_", "nth"})
PICKS = frozenset({"first", "last"})
ACTIONS = frozenset(
    {"check", "click", "dblclick", "fill", "hover", "press", "select_option", "tap", "uncheck"}
)
SUFFIX = "Locators"
ROOTED_FOLDERS = ("panels", "widgets")
"""Their objects are given a root Locator: they never see the Page."""


def locator_problems(source: str, *, rooted: bool) -> list[str]:
    problems: list[str] = []

    def visit(node: ast.AST, inside: bool) -> None:
        if isinstance(node, ast.ClassDef):
            inside = node.name.endswith(SUFFIX)
            if inside:
                problems.extend(_not_locators(node))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name = node.func.attr
            if not inside and (name.startswith("get_by_") or name in BUILDERS):
                problems.append(f"line {node.lineno}: {name}() outside a {SUFFIX} class")
            if name in ACTIONS and _is_raw_row(node.func.value):
                problems.append(f"line {node.lineno}: {name}() on a row locator: use a row object")
        if isinstance(node, ast.Attribute):
            if not inside and node.attr in PICKS:
                problems.append(f"line {node.lineno}: .{node.attr} outside a {SUFFIX} class")
            if rooted and node.attr == "page":
                problems.append(f"line {node.lineno}: reaches the page through .page")
        imports = isinstance(node, ast.ImportFrom) and any(a.name == "Page" for a in node.names)
        if rooted and imports:
            problems.append("imports Page")
        for child in ast.iter_child_nodes(node):
            visit(child, inside)

    visit(ast.parse(source), False)
    return problems


def assertion_problems(source: str) -> list[str]:
    """Page, panel and widget objects only act. The one exception is a method named
    ``assert_*`` (a page's ``assert_loaded``): only there may ``expect`` or ``assert`` appear."""
    problems: list[str] = []

    def visit(node: ast.AST, allowed: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            allowed = node.name.startswith("assert_")
        if isinstance(node, ast.Assert) and not allowed:
            problems.append(f"line {node.lineno}: assert outside an assert_* method")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "expect"
            and not allowed
        ):
            problems.append(f"line {node.lineno}: expect() outside an assert_* method")
        for child in ast.iter_child_nodes(node):
            visit(child, allowed)

    visit(ast.parse(source), False)
    return problems


def _is_raw_row(node: ast.expr) -> bool:
    """``<x>.locators.row(...)`` or ``<x>.locators.<thing>_row(...)``: a row's locator, which
    only its row object acts on. One kept in a variable first is for the reviewer."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    factory, owner = node.func.attr, node.func.value
    named_row = factory == "row" or factory.endswith("_row")
    return named_row and isinstance(owner, ast.Attribute) and owner.attr == "locators"


def _not_locators(node: ast.ClassDef) -> list[str]:
    return [
        f"{node.name}.{member.name} does not return a Locator"
        for member in node.body
        if isinstance(member, ast.FunctionDef)
        and member.name != "__init__"
        and not (isinstance(member.returns, ast.Name) and member.returns.id == "Locator")
    ]


def _checked_files() -> list[Path]:
    folders = (UI / "pages", UI / "panels", UI / "widgets", REPOSITORY / "tests/ui")
    return sorted(path for folder in folders for path in folder.rglob("*.py"))


@pytest.mark.parametrize("path", _checked_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_only_locators_classes_build_locators(path: Path) -> None:
    rooted = path.parent.name in ROOTED_FOLDERS

    assert locator_problems(path.read_text(), rooted=rooted) == []


@pytest.mark.parametrize(
    "path",
    [p for p in _checked_files() if "tests/infra/ui" in str(p)],
    ids=lambda p: str(p.relative_to(REPOSITORY)),
)
def test_only_assert_methods_of_ui_objects_assert(path: Path) -> None:
    assert assertion_problems(path.read_text()) == []


def test_the_check_finds_the_files() -> None:
    found = {str(p.relative_to(REPOSITORY / "tests")) for p in _checked_files()}

    assert {
        "infra/ui/pages/fleet.py",
        "infra/ui/panels/alerts.py",
        "infra/ui/widgets/select.py",
        "ui/test_alerts.py",
    } <= found


@pytest.mark.parametrize(
    "source",
    [
        "class Panel:\n    def act(self):\n        self.root.get_by_role('button').click()",
        "class Panel:\n    def act(self):\n        self.root.locator('div').click()",
        "class Panel:\n    def row(self):\n        return self.locators.rows.filter(has_text='x')",
        "class Panel:\n    def row(self):\n        return self.locators.rows.first",
        "def test_x(ui):\n    ui.root.get_by_test_id('x').click()",
        "class PanelLocators:\n    def name(self) -> str:\n        return 'x'",
        "class PanelLocators:\n    def click(self):\n        pass",
        "class Panel:\n    def open(self, i):\n        self.locators.row(i).click()",
        "def test_x(page_object):\n    page_object.locators.alert_row('a').click()",
    ],
)
def test_the_check_refuses_locators_in_the_wrong_place(source: str) -> None:
    assert locator_problems(source, rooted=False) != []


@pytest.mark.parametrize(
    "source",
    [
        "from playwright.sync_api import Locator, Page",
        "class PanelLocators:\n    def text(self) -> Locator:\n"
        "        return self._root.page.get_by_text('x')",
    ],
)
def test_the_check_keeps_panels_away_from_the_page(source: str) -> None:
    assert locator_problems(source, rooted=True) != []


def test_the_check_allows_a_locators_class_and_the_actions_that_use_it() -> None:
    source = (
        "class PanelLocators:\n"
        "    def __init__(self, root):\n        self._root = root\n"
        "    @property\n"
        "    def latest(self) -> Locator:\n"
        "        return self._root.get_by_role('listitem').first\n"
        "class Panel:\n"
        "    def __init__(self, root):\n        self.locators = PanelLocators(root)\n"
        "    def act(self):\n        self.locators.latest.click()\n"
        "    def row(self, i):\n        return Row(self.locators.row(i))\n"
        "    def choose(self, label):\n        self.locators.button(label).click()\n"
    )

    assert locator_problems(source, rooted=True) == []


@pytest.mark.parametrize(
    "source",
    [
        "class Page:\n    def open(self):\n        expect(self.locators.heading).to_be_visible()",
        "class Page:\n    def act(self):\n        assert self.ready",
        "class Page:\n    def assert_loaded(self):\n        pass\n"
        "    def open(self):\n        expect(self.x).to_be_visible()",
    ],
)
def test_the_check_refuses_assertions_outside_assert_methods(source: str) -> None:
    assert assertion_problems(source) != []


def test_the_check_allows_assertions_inside_assert_methods() -> None:
    source = (
        "class Page:\n"
        "    def assert_loaded(self):\n"
        "        expect(self.locators.heading).to_be_visible()\n"
        "        assert self.ready\n"
        "    def open(self):\n"
        "        self.assert_loaded()\n"
    )

    assert assertion_problems(source) == []
