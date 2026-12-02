"""The shape of the tests under tests/api, tests/ui and tests/canary. They stay free of plumbing (no
wiring fixture, no framework class built), and every test sits in a suite: a ``Test...``
class with no base class. Read from the source, so nothing has to run."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.infra_tests.conftest import REPOSITORY

WIRING_FIXTURES = frozenset(
    {
        "settings",
        "staff_workspace",
        "redactor",
        "framework_log",
        "api_sessions",
        "edge_probes",
        "actor_factory",
        "shared_actors",
        "actors",
        "simulator",
        "worker_tag",
        "namespace_factory",
        "namespaces",
        "drone_factory_for",
        "live_events",
        "codec",
        "browser_host",
        "session_factory",
        "role_sessions",
        "browser_scope",
        "browser_artifacts",
        "artifacts_workspace",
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
VALUES = frozenset({"GeoPoint", "Waypoint", "Ack", "Nack", "NoReply"})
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


def suite_problems_in(source: str) -> list[str]:
    tree = ast.parse(source)
    suites = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name.startswith("Test")]
    in_suites = {id(member) for suite in suites for member in suite.body}
    problems = [
        f"{node.name} is not a method of a Test class"
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and _is_test(node)
        and id(node) not in in_suites
    ]
    for suite in suites:
        if suite.bases or suite.keywords:
            problems.append(f"{suite.name} has a base class")
    return problems


def try_problems_in(source: str) -> list[str]:
    """Tests with a ``try`` statement in their body. Setup and cleanup belong in a fixture
    (``yield``), and an expected error in ``pytest.raises``."""
    return [
        f"{node.name} has try/except/finally"
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name.startswith("test_")
        and any(isinstance(inner, ast.Try) for inner in ast.walk(node))
    ]


NEEDS_THE_SIMULATOR = frozenset({"launch", "reserve", "take_off", "lose_link"})
"""What only a simulated drone does."""


def unmarked_simulator_use_in(source: str) -> list[str]:
    """Suites that use a simulated drone without ``@pytest.mark.real_sim``."""
    problems: list[str] = []
    for suite in (n for n in ast.parse(source).body if isinstance(n, ast.ClassDef)):
        marked = any(ast.unparse(d) == "pytest.mark.real_sim" for d in suite.decorator_list)
        used = {
            node.func.attr
            for node in ast.walk(suite)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in NEEDS_THE_SIMULATOR
        }
        if used and not marked:
            problems.append(f"{suite.name} calls {', '.join(sorted(used))} without real_sim")
    return problems


def _is_test(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
        "test_"
    )


def _test_files() -> list[Path]:
    return sorted(
        path
        for folder in ("api", "ui", "canary")
        for path in (REPOSITORY / "tests" / folder).rglob("*.py")
    )


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_e2e_test_code_holds_no_plumbing(path: Path) -> None:
    assert plumbing_in(path.read_text()) == []


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_every_e2e_test_sits_in_a_suite(path: Path) -> None:
    assert suite_problems_in(path.read_text()) == []


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_no_e2e_test_has_a_try_statement(path: Path) -> None:
    assert try_problems_in(path.read_text()) == []


@pytest.mark.parametrize(
    "body",
    [
        "try:\n            x = 1\n        finally:\n            x = 2",
        "try:\n            x = 1\n        except ValueError:\n            x = 2",
        "if True:\n            try:\n                x = 1\n            except Exception:\n"
        "                x = 2",
    ],
    ids=["finally", "except", "nested"],
)
def test_the_check_finds_a_try_in_a_test(body: str) -> None:
    source = f"class TestX:\n    def test_a(self, skyhaul):\n        {body}"

    assert try_problems_in(source) == ["test_a has try/except/finally"]


def test_the_check_allows_a_try_in_a_fixture_or_a_helper() -> None:
    source = (
        "class TestX:\n"
        "    @pytest.fixture\n"
        "    def tidy(self):\n"
        "        try:\n            yield\n        finally:\n            pass\n"
        "    def test_a(self, tidy): pass"
    )

    assert try_problems_in(source) == []


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_a_suite_that_uses_a_simulated_drone_is_marked_real_sim(path: Path) -> None:
    assert unmarked_simulator_use_in(path.read_text()) == []


@pytest.mark.parametrize("call", ["launch()", "reserve(2)", "take_off(d)", "lose_link(d)"])
def test_the_check_finds_an_unmarked_use_of_the_simulator(call: str) -> None:
    suite = f"class TestX:\n    def test_a(self, skyhaul):\n        skyhaul.drones.{call}"

    assert unmarked_simulator_use_in(suite) != []
    assert unmarked_simulator_use_in("@pytest.mark.real_sim\n" + suite) == []


_TWO_TESTS = "    def test_a(self): pass\n    def test_b(self): pass\n"


@pytest.mark.parametrize(
    "source",
    [
        "def test_x(skyhaul): pass",
        "class Helpers:\n" + _TWO_TESTS,
        "class TestX(Base):\n" + _TWO_TESTS,
        "class TestX(metaclass=Meta):\n" + _TWO_TESTS,
        "class TestX:\n    class TestY:\n        def test_a(self): pass",
    ],
)
def test_the_check_refuses_a_test_outside_a_proper_suite(source: str) -> None:
    assert suite_problems_in(source) != []


def test_the_check_allows_a_suite_of_one_test() -> None:
    assert suite_problems_in("class TestX:\n    def test_a(self): pass") == []


def test_the_check_allows_a_suite_with_helpers_beside_it() -> None:
    assert suite_problems_in("def north_of(point): pass\nclass TestX:\n" + _TWO_TESTS) == []


def test_the_check_finds_the_files() -> None:
    found = {str(p.relative_to(REPOSITORY / "tests")) for p in _test_files()}

    assert {"api/test_commands.py", "api/test_drones.py", "ui/test_alerts.py"} <= found


@pytest.mark.parametrize(
    "source",
    [
        "def test_x(skyhaul, settings): pass",
        "def test_x(staff_workspace): pass",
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
