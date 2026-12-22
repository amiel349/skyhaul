"""No ``try``/``except``/``finally`` in a test, in any test of the repository.

Cleanup (a connection, a thread, a temporary setting, a subprocess) is a fixture that
``yield``s, so it also runs after a failure; an expected error is ``pytest.raises``; a thread
worker that catches is a module-level helper. Fixtures, helpers and classes may use ``try``:
the rule is about ``test_*`` functions, nested functions included. Read from the source, so
nothing has to run.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.infra_tests.conftest import REPOSITORY

TEST_FILE_PATTERNS = (
    "tests/**/*.py",
    "scripts/**/*.py",
    "services/*/tests/**/*.py",
    "services/*/test_*.py",
    "contracts/tests/**/*.py",
)
"""Where Python tests live. Every pattern is relative to the repository root."""
SKIPPED_FOLDERS = frozenset({"node_modules", ".venv", "__pycache__"})


def try_problems_in(source: str) -> list[str]:
    """Tests with a ``try`` statement in their body or in a function nested in it."""
    return [
        f"{node.name} has try/except/finally"
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name.startswith("test_")
        and any(isinstance(inner, ast.Try | ast.TryStar) for inner in ast.walk(node))
    ]


def _python_test_files() -> list[Path]:
    found = {
        path
        for pattern in TEST_FILE_PATTERNS
        for path in REPOSITORY.glob(pattern)
        if path.is_file() and not SKIPPED_FOLDERS & set(path.relative_to(REPOSITORY).parts)
    }
    return sorted(found)


def test_no_test_in_the_repository_has_a_try_statement() -> None:
    problems = [
        f"{path.relative_to(REPOSITORY)}: {problem}"
        for path in _python_test_files()
        for problem in try_problems_in(path.read_text())
    ]

    assert problems == []


def test_the_check_scans_every_layer() -> None:
    found = {str(path.relative_to(REPOSITORY)) for path in _python_test_files()}

    assert {
        "tests/e2e/api/test_commands.py",
        "tests/infra_tests/test_recordings.py",
        "scripts/test_seed.py",
        "services/api/tests/integration/test_sandbox_reaper.py",
        "services/api/tests/api/edge/test_health.py",
        "services/drone_sim/tests/concurrency/test_board_concurrency.py",
        "services/fleet_core/tests/integration/test_migrations.py",
        "contracts/tests/integration/test_topology_declare.py",
    } <= found


@pytest.mark.parametrize(
    "body",
    [
        "try:\n            x = 1\n        finally:\n            x = 2",
        "try:\n            x = 1\n        except ValueError:\n            x = 2",
        "if True:\n            try:\n                x = 1\n            except Exception:\n"
        "                x = 2",
        "def worker():\n            try:\n                x = 1\n            except Exception:\n"
        "                x = 2",
    ],
    ids=["finally", "except", "nested statement", "nested function"],
)
def test_the_check_finds_a_try_in_a_test(body: str) -> None:
    source = f"class TestX:\n    def test_a(self, skyhaul):\n        {body}"

    assert try_problems_in(source) == ["test_a has try/except/finally"]


def test_the_check_finds_a_try_in_a_plain_function_test() -> None:
    source = "def test_a():\n    try:\n        pass\n    finally:\n        pass"

    assert try_problems_in(source) == ["test_a has try/except/finally"]


def test_the_check_allows_a_try_in_a_fixture_or_a_helper() -> None:
    source = (
        "def helper():\n    try:\n        pass\n    except Exception:\n        pass\n"
        "class TestX:\n"
        "    @pytest.fixture\n"
        "    def tidy(self):\n"
        "        try:\n            yield\n        finally:\n            pass\n"
        "    def test_a(self, tidy): pass"
    )

    assert try_problems_in(source) == []
