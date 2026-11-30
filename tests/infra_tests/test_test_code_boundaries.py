"""Tests stay free of plumbing: no file under tests/api or tests/ui asks for a wiring
fixture or builds a framework class. Read from the source, so nothing has to run."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.infra_tests.conftest import REPOSITORY

WIRING_FIXTURES = frozenset(
    {
        "settings",
        "namespace",
        "redactor",
        "framework_log",
        "api_sessions",
        "actor_factory",
        "shared_actors",
        "actors",
        "simulator",
        "worker_tag",
        "namespace_factory",
        "namespaces",
        "drone_factory_for",
        "browser_host",
        "session_factory",
        "role_sessions",
        "browser_scope",
        "browser_evidence",
        "evidence_workspace",
        # pytest-playwright's: a test reaches a browser only through an actor's `ui`.
        "playwright",
        "browser",
        "browser_type",
        "browser_type_launch_args",
        "launch_browser",
        "context",
        "new_context",
        "page",
    }
)
WIRING_MODULES = ("tests.infra.settings", "tests.infra.timeouts", "tests.conftest")
VALUES = frozenset({"GeoPoint"})
"""Framework classes a test may build: plain data."""
PLAYWRIGHT_NAMES = frozenset({"expect"})
"""All a test takes from Playwright."""
FIXED_WAITS = frozenset({"sleep", "wait_for_timeout"})


def plumbing_in(source: str) -> list[str]:
    tree = ast.parse(source)
    problems: list[str] = []
    framework_classes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom | ast.Import):
            module = node.module or "" if isinstance(node, ast.ImportFrom) else ""
            names = [alias.name for alias in node.names]
            for imported in [module, *(names if not module else [])]:
                if imported.startswith(WIRING_MODULES):
                    problems.append(f"imports {imported}")
                if imported.startswith("playwright"):
                    taken = set(names) if module else {imported}
                    problems += [f"imports {n} from Playwright" for n in taken - PLAYWRIGHT_NAMES]
            if module.startswith("tests.infra"):
                framework_classes |= {a.asname or a.name for a in node.names if a.name[0].isupper()}
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            arguments = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            requested = {a.arg for a in arguments} & WIRING_FIXTURES
            problems += [f"{node.name} requests {name}" for name in sorted(requested)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called = node.func.id if isinstance(node.func, ast.Name) else None
            if called in framework_classes - VALUES:
                problems.append(f"builds {called}")
            waited = called or getattr(node.func, "attr", None)
            if waited in FIXED_WAITS:
                problems.append(f"waits a fixed time with {waited}")
            # The other ways to ask for a fixture, by name.
            attribute = node.func.attr if isinstance(node.func, ast.Attribute) else None
            if attribute in ("usefixtures", "getfixturevalue"):
                asked = {str(a.value) for a in node.args if isinstance(a, ast.Constant)}
                problems += [f"requests {name}" for name in sorted(asked & WIRING_FIXTURES)]
        elif isinstance(node, ast.Constant) and node.value == "networkidle":
            problems.append("waits for the network to be idle")
    return problems


def _test_files() -> list[Path]:
    return sorted(
        path for folder in ("api", "ui") for path in (REPOSITORY / "tests" / folder).rglob("*.py")
    )


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_e2e_test_code_holds_no_plumbing(path: Path) -> None:
    assert plumbing_in(path.read_text()) == []


def test_the_check_finds_the_files() -> None:
    found = {str(p.relative_to(REPOSITORY / "tests")) for p in _test_files()}

    assert {"api/test_commands.py", "api/test_drones.py", "ui/test_alerts.py"} <= found


@pytest.mark.parametrize(
    "source",
    [
        "def test_x(skyhaul, settings): pass",
        "def test_x(namespace): pass",
        "class TestX:\n    def courier(self, simulator): pass",
        "@pytest.mark.usefixtures('settings')\ndef test_x(): pass",
        "def test_x(request):\n    request.getfixturevalue('shared_actors')",
        "from tests.infra.settings import Settings",
        "from tests.infra.timeouts import Timeouts",
        "import tests.infra.settings",
        "from tests.conftest import namespace",
        "from tests.infra.waiting import Waiter\ndef test_x():\n    Waiter(timeout=1)",
        "from tests.infra.api.client import ApiSessions as S\ndef test_x():\n    S(None)",
        "def test_x(page): pass",
        "def test_x(browser_scope): pass",
        "from playwright.sync_api import Page",
        "from playwright.sync_api import expect, sync_playwright",
        "import playwright.sync_api",
        "import time\ndef test_x():\n    time.sleep(1)",
        "def test_x(skyhaul):\n    skyhaul.page.wait_for_timeout(500)",
        "def test_x(page_object):\n    page_object.wait_for_load_state('networkidle')",
    ],
)
def test_the_check_refuses_plumbing(source: str) -> None:
    assert plumbing_in(source) != []


def test_the_check_allows_what_tests_are_meant_to_do() -> None:
    source = (
        "from playwright.sync_api import expect\n"
        "from tests.infra.api.models import GeoPoint, StaffRole\n"
        "from tests.infra.skyhaul import Skyhaul\n"
        "def test_x(skyhaul: Skyhaul, skyhaul_api, skyhaul_db, suite_drones):\n"
        "    skyhaul.new_actor(StaffRole.VIEWER)\n"
        "    skyhaul.drones.register(home=GeoPoint(lat=1, lon=2))\n"
    )

    assert plumbing_in(source) == []
