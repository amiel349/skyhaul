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
        "fake_llm_transport",
        "scripted_chat",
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
            if module.startswith(("tests.infra", "tests.client")):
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


NEEDS_THE_SIMULATOR = frozenset({"launch", "reserve", "take_off", "lose_link"})
"""What only a simulated drone does."""


def unmarked_simulator_use_in(source: str) -> list[str]:
    """Tests that reach a simulated drone without ``@pytest.mark.real_sim`` on the test or on
    its suite. A test reaches what its body calls, the suite's fixtures it asks for (by
    argument or ``usefixtures``), the suite's autouse fixtures and ``self.`` helpers, and
    whatever those reach in turn."""
    problems: list[str] = []
    for suite in (n for n in ast.parse(source).body if isinstance(n, ast.ClassDef)):
        if _marked_real_sim(suite):
            continue
        methods = {
            m.name: m for m in suite.body if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        autouse = [n for n, m in methods.items() if "autouse=True" in _decorators(m)]
        for test in (m for m in methods.values() if _is_test(m) and not _marked_real_sim(m)):
            reached = _reached(test, methods, autouse)
            used = set().union(*(_simulator_calls(methods.get(n, test)) for n in reached))
            if used:
                problems.append(f"{test.name} reaches {', '.join(sorted(used))} without real_sim")
    return problems


def _decorators(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    return " ".join(ast.unparse(d) for d in node.decorator_list)


def _names_used(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Suite members a method may reach: its arguments, ``usefixtures`` and ``self.`` calls."""
    names = {a.arg for a in (*node.args.args, *node.args.kwonlyargs)}
    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Call) and ast.unparse(decorator.func).endswith("usefixtures"):
            names |= {str(a.value) for a in decorator.args if isinstance(a, ast.Constant)}
    for n in ast.walk(node):
        if (
            isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name)
            and n.value.id in ("self", "cls")
        ):
            names.add(n.attr)
    return names


def _reached(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    autouse: list[str],
) -> set[str]:
    reached, todo = {test.name}, [test.name, *autouse]
    while todo:
        name = todo.pop()
        reached.add(name)
        node = methods.get(name)
        if node is not None:
            todo += [n for n in _names_used(node) if n in methods and n not in reached]
    return reached


def _marked_real_sim(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(ast.unparse(d) == "pytest.mark.real_sim" for d in node.decorator_list)


def _simulator_calls(node: ast.AST) -> set[str]:
    return {
        n.func.attr
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in NEEDS_THE_SIMULATOR
    }


MIN_TESTS_PER_SUITE = 2
"""E2E tests are expensive: a suite shares its setup across several of them."""
SINGLE_TEST_SUITES = {
    "tests/api/test_copilot.py::TestCopilot": "the one API proof that a chat launch reaches the "
    "simulator; no other API suite shares its visitor setup",
    "tests/api/test_visitors.py::TestVisitorIsolation": "the one deployed proof that a visitor is "
    "refused another's drone; the API layer's isolation walk holds the rule for every route",
}
"""Suites allowed one test, each with the reason. Keep it short: merge a suite when it can."""


def suite_size_problems_in(
    source: str, *, one_suite: bool = True, allowed_single: frozenset[str] = frozenset()
) -> list[str]:
    """At least two tests in each ``Test`` class and, with ``one_suite`` (UI files), one such
    class per file. A parametrized test counts once per case it lists."""
    suites = [
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.ClassDef) and n.name.startswith("Test")
    ]
    problems = []
    if one_suite and len(suites) > 1:
        problems.append(
            f"{len(suites)} Test classes ({', '.join(s.name for s in suites)}): one per file"
        )
    for suite in suites:
        size = sum(_cases(m) for m in suite.body if _is_test(m))
        if size < MIN_TESTS_PER_SUITE and suite.name not in allowed_single:
            problems.append(f"{suite.name} has {size} test(s): at least {MIN_TESTS_PER_SUITE}")
    return problems


def _cases(test: ast.AST) -> int:
    assert isinstance(test, ast.FunctionDef | ast.AsyncFunctionDef)
    for decorator in test.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and ast.unparse(decorator.func) == "pytest.mark.parametrize"
        ):
            values = decorator.args[1] if len(decorator.args) > 1 else None
            if isinstance(values, ast.List | ast.Tuple):
                return len(values.elts)
            return MIN_TESTS_PER_SUITE  # cases built elsewhere: assume more than one
    return 1


def _is_test(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
        "test_"
    )


def _test_files() -> list[Path]:
    """The tests and their helpers. Not tests/ui/infra, the browser layer of the framework,
    nor a conftest, which is wiring."""
    return sorted(
        path
        for folder in ("api", "ui", "canary")
        for path in (REPOSITORY / "tests" / folder).rglob("*.py")
        if path.name != "conftest.py" and "infra" not in path.relative_to(REPOSITORY).parts
    )


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_e2e_test_code_holds_no_plumbing(path: Path) -> None:
    assert plumbing_in(path.read_text()) == []


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_every_e2e_test_sits_in_a_suite(path: Path) -> None:
    assert suite_problems_in(path.read_text()) == []


def _suite_files() -> list[Path]:
    """The E2E suites: the canary is one test on purpose."""
    return [p for p in _test_files() if p.name.startswith("test_") and "canary" not in p.parts]


@pytest.mark.parametrize("path", _suite_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_every_suite_holds_two_tests_or_more_and_a_ui_file_one_suite(path: Path) -> None:
    relative = path.relative_to(REPOSITORY).as_posix()
    allowed = frozenset(
        s.partition("::")[2] for s in SINGLE_TEST_SUITES if s.startswith(f"{relative}::")
    )

    one_suite = relative.startswith("tests/ui/")
    problems = suite_size_problems_in(path.read_text(), one_suite=one_suite, allowed_single=allowed)

    assert problems == []


def test_every_allowed_single_test_suite_still_has_one_test() -> None:
    for suite in SINGLE_TEST_SUITES:
        path, _, name = suite.partition("::")
        source = (REPOSITORY / path).read_text()
        assert f"class {name}:" in source, f"{suite}: gone, remove it from the list"
        assert suite_size_problems_in(source, one_suite=False) != [], (
            f"{suite}: has two tests now, remove it from the list"
        )


@pytest.mark.parametrize(
    "source",
    [
        "class TestA:\n"
        + "    def test_a(self): pass\n    def test_b(self): pass\n" * 2
        + "class TestB:\n    def test_a(self): pass\n    def test_b(self): pass\n",
        "class TestA:\n    def test_a(self): pass\n",
        "class TestA:\n    @pytest.mark.parametrize('x', [1])\n    def test_a(self, x): pass\n",
    ],
)
def test_the_check_refuses_two_suites_in_a_file_or_a_suite_of_one_test(source: str) -> None:
    assert suite_size_problems_in(source) != []


def test_the_check_allows_two_suites_in_an_api_file() -> None:
    two = "    def test_a(self): pass\n    def test_b(self): pass\n"

    assert suite_size_problems_in(f"class TestA:\n{two}class TestB:\n{two}", one_suite=False) == []


def test_the_check_counts_cases_and_allows_helpers_and_listed_exceptions() -> None:
    parametrized = "    @pytest.mark.parametrize('x', [1, 2])\n    def test_a(self, x): pass\n"

    assert (
        suite_size_problems_in("class Visit(NamedTuple): pass\nclass TestA:\n" + parametrized) == []
    )
    single = "class TestA:\n    def test_a(self): pass\n"
    assert suite_size_problems_in(single, allowed_single=frozenset({"TestA"})) == []


@pytest.mark.parametrize("path", _test_files(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_a_suite_that_uses_a_simulated_drone_is_marked_real_sim(path: Path) -> None:
    assert unmarked_simulator_use_in(path.read_text()) == []


@pytest.mark.parametrize("call", ["launch()", "reserve(2)", "take_off(d)", "lose_link(d)"])
def test_the_check_finds_an_unmarked_use_of_the_simulator(call: str) -> None:
    suite = f"class TestX:\n    def test_a(self, skyhaul):\n        skyhaul.drones.{call}"

    assert unmarked_simulator_use_in(suite) != []
    assert unmarked_simulator_use_in("@pytest.mark.real_sim\n" + suite) == []
    on_the_test = suite.replace("    def test_a", "    @pytest.mark.real_sim\n    def test_a")
    assert unmarked_simulator_use_in(on_the_test) == []


def test_the_check_finds_a_simulator_reached_through_a_fixture_of_the_suite() -> None:
    suite = (
        "class TestX:\n"
        "    def reserve(self, suite_drones):\n        return suite_drones.reserve(2)\n"
        "    def test_a(self, reserve): pass\n"
        "    def test_b(self): pass\n"
    )

    assert unmarked_simulator_use_in(suite) == ["test_a reaches reserve without real_sim"]


_FLIES = "        skyhaul.drones.launch()\n"


@pytest.mark.parametrize(
    "suite",
    [
        "class TestX:\n    @pytest.fixture(autouse=True)\n    def fly(self, skyhaul):\n"
        + _FLIES
        + "    def test_a(self): pass\n",
        "class TestX:\n    def reserve(self, suite_drones):\n        suite_drones.reserve(2)\n"
        "    def drone(self, reserve): pass\n    def test_a(self, drone): pass\n",
        "class TestX:\n    def fly(self, skyhaul):\n"
        + _FLIES
        + "    @pytest.mark.usefixtures('fly')\n    def test_a(self): pass\n",
        "class TestX:\n    def _fly(self, skyhaul):\n"
        + _FLIES
        + "    def test_a(self, skyhaul):\n        self._fly(skyhaul)\n",
    ],
    ids=["autouse", "chain", "usefixtures", "helper"],
)
def test_the_check_follows_every_way_a_test_reaches_the_simulator(suite: str) -> None:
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
    assert not any(name.startswith("ui/infra/") for name in found)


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
        "from tests.client.client import ApiSessions as S\ndef test_x():\n    S(None)",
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
        "from tests.client.models import GeoPoint, StaffRole\n"
        "from tests.infra.skyhaul import Skyhaul\n"
        "def test_x(skyhaul: Skyhaul, skyhaul_api, skyhaul_db, suite_drones):\n"
        "    skyhaul.new_actor(StaffRole.VIEWER)\n"
        "    skyhaul.drones.register(home=GeoPoint(lat=1, lon=2))\n"
    )

    assert plumbing_in(source) == []
