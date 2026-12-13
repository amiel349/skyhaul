"""The layers of the E2E framework, read from the source and proved in a fresh interpreter:

- tests/infra, the core, and the root conftest import neither the browser layer nor Playwright;
- tests/api imports neither, so an API run never loads a browser library;
- tests/ui/infra, the browser layer, builds on the core and never on a suite.

A browser in an API test is a type error: there ``skyhaul`` is the core ``Skyhaul``, with no
``ui`` (tests/ui/infra/facade.py)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from tests.infra_tests.conftest import REPOSITORY

BROWSER = ("tests.ui", "playwright", "pytest_playwright")
RULES: dict[str, tuple[str, ...]] = {
    "tests/infra": BROWSER,
    "tests/conftest.py": BROWSER,
    "tests/api": BROWSER,
    "tests/ui/infra": ("tests.api", "tests.canary"),
}


def imports_of(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


def refused_imports(source: str, refused: tuple[str, ...]) -> set[str]:
    return {
        module
        for module in imports_of(source)
        if any(module == name or module.startswith(f"{name}.") for name in refused)
    }


def _checked() -> list[tuple[Path, tuple[str, ...]]]:
    checked: list[tuple[Path, tuple[str, ...]]] = []
    for place, refused in RULES.items():
        root = REPOSITORY / place
        paths = [root] if root.is_file() else sorted(root.rglob("*.py"))
        checked += [(path, refused) for path in paths]
    return checked


@pytest.mark.parametrize(
    ("path", "refused"),
    _checked(),
    ids=[str(path.relative_to(REPOSITORY)) for path, _ in _checked()],
)
def test_each_layer_imports_only_what_it_builds_on(path: Path, refused: tuple[str, ...]) -> None:
    assert refused_imports(path.read_text(), refused) == set()


def test_loading_the_api_suites_loads_no_browser_code() -> None:
    """Catches what the source check cannot: an import through a module in between."""
    modules = sorted(
        ".".join(path.relative_to(REPOSITORY).with_suffix("").parts)
        for path in (REPOSITORY / "tests/api").glob("*.py")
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


def test_the_check_reads_every_kind_of_import() -> None:
    source = "import playwright.sync_api\nfrom tests.ui.infra.scope import BrowserScope\n"

    assert imports_of(source) == {"playwright.sync_api", "tests.ui.infra.scope"}


def test_the_check_refuses_a_browser_import_and_not_a_name_that_only_starts_alike() -> None:
    source = "from tests.ui.infra.facade import UiSkyhaul\nimport playwrightish\nimport tests.uix\n"

    assert refused_imports(source, BROWSER) == {"tests.ui.infra.facade"}


def test_the_rules_cover_every_layer() -> None:
    covered = {str(path.relative_to(REPOSITORY)) for path, _ in _checked()}

    assert {
        "tests/conftest.py",
        "tests/infra/skyhaul.py",
        "tests/api/test_drones.py",
        "tests/ui/infra/facade.py",
    } <= covered
