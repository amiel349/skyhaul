"""The layers of the E2E framework, read from the source and proved in a fresh interpreter:

- tests/infra, the core, and the root conftest import neither the browser layer nor Playwright;
- tests/e2e/api imports neither: no module of the browser layer and no browser fixture reaches
  an API test (the pytest-playwright plugin still loads with pytest, as any installed plugin);
- tests/e2e/ui/infra, the browser layer, builds on the core and on itself, never on a suite;
- tests/client, the one HTTP client (ADR 0028), imports no other test package, no browser and no
  service, so the API layer can use it without reaching the E2E framework;
- the API layer (services/*/tests/api, api_environment) imports nothing from tests/infra or the
  browser layer.

A browser in an API test is a type error: there ``skyhaul`` is the core ``Skyhaul``, with no
``ui`` (tests/e2e/ui/infra/facade.py)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from tests.infra_tests.conftest import REPOSITORY

BROWSER = ("tests.e2e.ui", "playwright", "pytest_playwright")
SERVICES = (
    "skyhaul_api",
    "skyhaul_ingestor",
    "skyhaul_drone_sim",
    "skyhaul_copilot",
    "skyhaul_mcp_sim",
    "skyhaul_fleet_core",
)
E2E = ("tests.infra", "tests.e2e", "tests.canary", "tests.conftest")
RULES: dict[str, tuple[str, ...]] = {
    "tests/infra": BROWSER,
    "tests/conftest.py": BROWSER,
    "tests/e2e/api": BROWSER,
    "tests/e2e/ui/infra": ("tests.e2e.api", "tests.canary", "tests.e2e.ui"),
    "tests/client": (*E2E, *BROWSER, *SERVICES),
    "services/api/tests/api": (*E2E, *BROWSER),
    "services/api/tests/api_environment": (*E2E, *BROWSER),
    "services/copilot/tests/api": (*E2E, *BROWSER),
    "services/drone_sim/tests/api": (*E2E, *BROWSER),
}
ALLOWED: dict[str, tuple[str, ...]] = {"tests/e2e/ui/infra": ("tests.e2e.ui.infra",)}
"""Inside a refused name, what a layer may still import: the browser layer, itself."""


def imports_of(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


def _within(module: str, names: tuple[str, ...]) -> bool:
    return any(module == name or module.startswith(f"{name}.") for name in names)


def refused_imports(
    source: str, refused: tuple[str, ...], allowed: tuple[str, ...] = ()
) -> set[str]:
    return {
        module
        for module in imports_of(source)
        if _within(module, refused) and not _within(module, allowed)
    }


def _checked() -> list[tuple[Path, str]]:
    checked: list[tuple[Path, str]] = []
    for place in RULES:
        root = REPOSITORY / place
        paths = [root] if root.is_file() else sorted(root.rglob("*.py"))
        checked += [(path, place) for path in paths]
    return checked


@pytest.mark.parametrize(
    ("path", "place"),
    _checked(),
    ids=[str(path.relative_to(REPOSITORY)) for path, _ in _checked()],
)
def test_each_layer_imports_only_what_it_builds_on(path: Path, place: str) -> None:
    found = refused_imports(path.read_text(), RULES[place], ALLOWED.get(place, ()))

    assert found == set()


API_LAYER_TESTS_MAY_IMPORT = frozenset(
    {
        "skyhaul_api",
        "skyhaul_api.config",
        "skyhaul_fleet_core.models",
        "skyhaul_copilot",
        "skyhaul_copilot.config",
    }
)
"""From a service, an API-layer test file takes the app and its config, and the models as data:
exactly these modules, not what is below them. ``api_environment``, which the ``skyhaul``
fixtures are built from, may take more: what starts and stops the app."""


def service_imports_beyond_the_app(source: str) -> set[str]:
    return {
        module
        for module in imports_of(source)
        if _within(module, SERVICES) and module not in API_LAYER_TESTS_MAY_IMPORT
    }


def _api_layer_tests() -> list[Path]:
    return sorted(REPOSITORY.glob("services/*/tests/api/**/test_*.py"))


@pytest.mark.parametrize("path", _api_layer_tests(), ids=lambda p: str(p.relative_to(REPOSITORY)))
def test_an_api_layer_test_file_imports_no_service_code_but_the_app_and_the_models(
    path: Path,
) -> None:
    assert service_imports_beyond_the_app(path.read_text()) == set()


def test_the_api_layer_service_rule_refuses_what_it_should() -> None:
    source = (
        "from skyhaul_api import create_app\n"
        "from skyhaul_api.config import Config\n"
        "from skyhaul_fleet_core.models import Role\n"
        "from skyhaul_api.auth.passwords import hash_password\n"
        "from skyhaul_fleet_core.migrate import alembic_config\n"
        "from skyhaul_copilot import create_app\n"
        "from skyhaul_copilot.config import CopilotConfig\n"
        "from skyhaul_copilot.access import Owner\n"
    )

    assert service_imports_beyond_the_app(source) == {
        "skyhaul_api.auth.passwords",
        "skyhaul_fleet_core.migrate",
        "skyhaul_copilot.access",
    }


def test_loading_the_api_suites_loads_no_browser_code() -> None:
    """Catches what the source check cannot: an import through a module in between. It loads
    the modules by hand, so it proves what this code imports, not what pytest's own plugins
    load."""
    modules = sorted(
        ".".join(path.relative_to(REPOSITORY).with_suffix("").parts)
        for path in (REPOSITORY / "tests/e2e/api").glob("*.py")
    )
    probe = (
        "import importlib, sys\n"
        f"for name in {['tests.conftest', *modules]!r}:\n"
        "    importlib.import_module(name)\n"
        f"print(sorted(m for m in sys.modules if m.startswith({BROWSER!r})))\n"
    )

    loaded = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", probe], cwd=REPOSITORY, capture_output=True, text=True, check=True
    )

    assert loaded.stdout.strip() == "[]"


def test_loading_the_client_loads_nothing_from_the_e2e_framework_or_a_service() -> None:
    """The runtime twin of the source check on tests/client: an import through a module in
    between would still load the E2E framework, the browser or a service."""
    modules = sorted(
        ".".join(path.relative_to(REPOSITORY).with_suffix("").parts).removesuffix(".__init__")
        for path in (REPOSITORY / "tests/client").rglob("*.py")
    )
    refused = RULES["tests/client"]
    probe = (
        "import importlib, sys\n"
        f"for name in {modules!r}:\n"
        "    importlib.import_module(name)\n"
        f"refused = {refused!r}\n"
        "print(sorted(m for m in sys.modules\n"
        "             if any(m == r or m.startswith(r + '.') for r in refused)))\n"
    )

    loaded = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", probe], cwd=REPOSITORY, capture_output=True, text=True, check=True
    )

    assert loaded.stdout.strip() == "[]"


def test_the_check_reads_every_kind_of_import() -> None:
    source = "from tests.e2e.ui.infra.scope import BrowserScope\nimport playwright.sync_api\n"

    assert imports_of(source) == {"tests.e2e.ui.infra.scope", "playwright.sync_api"}


def test_the_check_refuses_a_browser_import_and_not_a_name_that_only_starts_alike() -> None:
    source = (
        "from tests.e2e.ui.infra.facade import UiSkyhaul\n"
        "import playwrightish\n"
        "import tests.e2e.uix\n"
    )

    assert refused_imports(source, BROWSER) == {"tests.e2e.ui.infra.facade"}


def test_the_browser_layer_may_import_itself_and_not_a_ui_suite() -> None:
    rule, allowed = RULES["tests/e2e/ui/infra"], ALLOWED["tests/e2e/ui/infra"]
    source = (
        "from tests.e2e.ui.infra.scope import BrowserScope\n"
        "from tests.e2e.ui.test_alerts import TestAlerts\n"
        "import tests.e2e.ui.conftest\n"
    )

    assert refused_imports(source, rule, allowed) == {
        "tests.e2e.ui.test_alerts",
        "tests.e2e.ui.conftest",
    }


def test_the_client_imports_no_other_test_package_and_the_api_layer_no_e2e_framework() -> None:
    client = (
        "from tests.infra.skyhaul import Skyhaul\n"
        "import skyhaul_api\n"
        "from skyhaul_fleet_core.models import Role\n"
        "from tests.client.models import Mission\n"
    )
    api_layer = (
        "from tests.infra.waiting import Waiter\nfrom tests.client.client import SkyhaulApi\n"
    )

    assert refused_imports(client, RULES["tests/client"]) == {
        "tests.infra.skyhaul",
        "skyhaul_api",
        "skyhaul_fleet_core.models",
    }
    assert refused_imports(api_layer, RULES["services/api/tests/api"]) == {"tests.infra.waiting"}


def test_the_rules_cover_every_layer() -> None:
    covered = {str(path.relative_to(REPOSITORY)) for path, _ in _checked()}

    assert {
        "tests/conftest.py",
        "tests/infra/skyhaul.py",
        "tests/e2e/api/test_drones.py",
        "tests/e2e/ui/infra/facade.py",
        "tests/client/transport.py",
        "services/api/tests/api/conftest.py",
    } <= covered


# --- integration tests call functions, and patch nothing ------------------------------------

REFUSED_NAMES = frozenset(
    {"test_client", "monkeypatch", "MonkeyPatch", "patch", "mocker", "setattr"}
)
CALLS_WITH_A_PATH = frozenset(
    {"call", "delete", "get", "open", "patch", "post", "probe", "put", "request", "urlopen"}
)


def _starts_a_path(node: ast.expr) -> bool:
    if isinstance(node, ast.BinOp):  # PREFIX + "/drones"
        return _starts_a_path(node.left) or _starts_a_path(node.right)
    first = node.values[0] if isinstance(node, ast.JoinedStr) and node.values else node
    if isinstance(node, ast.JoinedStr) and isinstance(first, ast.FormattedValue):
        rest = [part for part in node.values if isinstance(part, ast.Constant)]
        return any(str(part.value).startswith("/") for part in rest)
    return isinstance(first, ast.Constant) and str(first.value).startswith(("/", "http"))


def not_for_integration(source: str) -> set[str]:
    """The Flask test client, a patch, or a request to a path written in the test."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        names = {
            getattr(node, field, None) for field in ("id", "attr", "arg", "name")
        } & REFUSED_NAMES
        found |= {str(name) for name in names}
        if isinstance(node, ast.Call):
            called = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            sent = [*node.args, *(keyword.value for keyword in node.keywords)]
            if called in CALLS_WITH_A_PATH and any(map(_starts_a_path, sent)):
                found.add(f"{called}(a path)")
    return found


@pytest.mark.parametrize(
    "path",
    sorted(REPOSITORY.glob("services/*/tests/integration/**/*.py")),
    ids=lambda p: str(p.relative_to(REPOSITORY)),
)
def test_an_integration_test_sends_no_request_to_a_path_and_patches_nothing(path: Path) -> None:
    assert not_for_integration(path.read_text()) == set()


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("app.test_client().get(route)", {"test_client"}),
        ("def test_it(monkeypatch): pass", {"monkeypatch"}),
        ("patcher = pytest.MonkeyPatch()", {"MonkeyPatch"}),
        ('sim.control.call("GET", f"/drones/{drone}")', {"call(a path)"}),
        ('client.post(f"{PREFIX}/auth/login", json=body)', {"post(a path)"}),
        ('httpx.get(url="http://127.0.0.1/healthz")', {"get(a path)"}),
        ('urlopen("http://127.0.0.1/healthz")', {"urlopen(a path)"}),
        ('client.get(PREFIX + "/drones")', {"get(a path)"}),
        ('with patch("skyhaul_api.x.y"): pass', {"patch"}),
        ('mock.patch.object(Flusher, "flush")', {"patch"}),
        ('mocker.patch("skyhaul_api.x")', {"mocker", "patch"}),
        ('setattr(consumer, "INGESTOR_QUEUE", "x")', {"setattr"}),
        ('client.get("drone:d001")', set()),
        ("sim.control.drones(namespace)", set()),
    ],
)
def test_the_integration_check_finds_what_it_is_for(source: str, found: set[str]) -> None:
    assert not_for_integration(source) == found


RUNS_A_SIMULATOR = "services/mcp_sim/tests/integration"
"""The one place below E2E with two services: the MCP server does nothing but drive one."""


SUPPORT_OF = {"sim_support": "skyhaul_drone_sim", "mcp_support": "skyhaul_mcp_sim"}
"""Test helpers that any service's tests can import, and the service they start or play."""


def other_services(source: str, own: str) -> set[str]:
    """Services other than ``own`` that a test imports, takes the helpers of, or runs (a
    command with ``-m``)."""
    named = imports_of(source)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.List):
            words = {str(word.value) for word in node.elts if isinstance(word, ast.Constant)}
            named |= words if "-m" in words else set()
    named |= {SUPPORT_OF[top] for name in named if (top := name.split(".")[0]) in SUPPORT_OF}
    runnable = set(SERVICES) - {own, "skyhaul_fleet_core"}  # a library, not a service
    return {service for service in runnable if any(_within(name, (service,)) for name in named)}


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('run([sys.executable, "-m", "skyhaul_drone_sim"])', {"skyhaul_drone_sim"}),
        ("from skyhaul_api import create_app", {"skyhaul_api"}),
        ("from sim_support.command_client import CommandClient", {"skyhaul_drone_sim"}),
        ("import mcp_support.harness", {"skyhaul_mcp_sim"}),
        ("from skyhaul_ingestor.consumer import run", set()),
        ("from skyhaul_fleet_core.models import Drone", set()),
        ('ROLES = ["skyhaul_api", "skyhaul_ingestor"]', set()),
    ],
)
def test_the_two_services_check_finds_what_it_is_for(source: str, found: set[str]) -> None:
    assert other_services(source, "skyhaul_ingestor") == found


def test_no_test_below_e2e_runs_two_services() -> None:
    found = {
        path.relative_to(REPOSITORY).as_posix(): others
        for path in REPOSITORY.glob("services/*/tests/**/*.py")
        if (
            others := other_services(
                path.read_text(), f"skyhaul_{path.relative_to(REPOSITORY).parts[1]}"
            )
        )
    }

    assert {Path(path).parent.as_posix() for path in found} == {RUNS_A_SIMULATOR}, found


LAYER_FOLDERS = frozenset({"unit", "concurrency", "contract", "integration", "api"})
# The folders of tests/ that a make target or a CI job runs; a test elsewhere would never run.
RUN_FOLDERS = (
    "tests/e2e/api",
    "tests/e2e/ui",
    "tests/canary",
    "tests/infra_tests",
    "tests/sandbox",
)


def _is_test_file(path: Path) -> bool:
    return path.name.startswith("test_") or path.name.endswith("_test.py")


def misplaced_tests(root: Path) -> list[str]:
    """Test files of a package that are not in ``<package>/tests/<a layer>/``, and test files of
    ``tests/`` that are in none of ``RUN_FOLDERS``."""
    misplaced = []
    for place, depth in (("services", 2), ("contracts", 1)):
        for path in (root / place).rglob("*.py"):
            parts = path.relative_to(root).parts
            if not _is_test_file(path):
                continue
            inside = parts[depth:-1]  # the folders between the package and the file
            if inside[:1] != ("tests",) or not LAYER_FOLDERS.intersection(inside[1:2]):
                misplaced.append("/".join(parts))
    for path in filter(_is_test_file, (root / "tests").rglob("*.py")):
        if not any(path.is_relative_to(root / folder) for folder in RUN_FOLDERS):
            misplaced.append(path.relative_to(root).as_posix())
    return sorted(misplaced)


def test_every_test_sits_in_a_folder_that_is_run() -> None:
    assert misplaced_tests(REPOSITORY) == []


def test_the_folder_check_finds_every_way_to_misplace_a_test(tmp_path: Path) -> None:
    misplaced = [
        "contracts/tests/test_loose.py",
        "services/api/test_loose.py",
        "services/api/tests/loose_test.py",
        "services/api/tests/test_loose.py",
        "services/api/tests/uint/test_loose.py",
        "tests/e2e/copilot/test_loose.py",
        "tests/e2e/test_loose.py",
        "tests/infra/test_loose.py",
        "tests/test_loose.py",
    ]
    placed = [
        "contracts/tests/contract/test_codec.py",
        "services/api/tests/api/fleet/test_drones.py",
        "services/api/tests/seam_fakes/fake_control.py",
        "services/api/tests/unit/conftest.py",
        "tests/canary/test_canary.py",
        "tests/e2e/api/test_drones.py",
        "tests/e2e/ui/infra/facade.py",
        "tests/e2e/ui/test_alerts.py",
        "tests/infra_tests/test_layers.py",
    ]
    for name in misplaced + placed:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()

    assert misplaced_tests(tmp_path) == misplaced
