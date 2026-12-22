"""Keep the E2E inventory in sync without importing the suites or starting the stack."""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

from tests.infra_tests.conftest import REPOSITORY

PLANS = REPOSITORY / "docs/architecture/e2e-plans"
SUITES = ("e2e/api", "e2e/ui", "canary")
TEST_LINK = re.compile(r"^\[(test_\w+)\]\(([^)]+)\)$", re.MULTILINE)


def test_each_e2e_test_has_one_plan_entry_linking_to_its_source() -> None:
    expected: Counter[tuple[Path, str]] = Counter()
    for suite in SUITES:
        for source in (REPOSITORY / "tests" / suite).rglob("test_*.py"):
            for node in ast.walk(ast.parse(source.read_text(), filename=str(source))):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name.startswith("test_"):
                    expected[source.relative_to(REPOSITORY), node.name] += 1

    documented: Counter[tuple[Path, str]] = Counter()
    for plan in PLANS.glob("*.md"):
        for name, target in TEST_LINK.findall(plan.read_text()):
            source = (plan.parent / target).resolve().relative_to(REPOSITORY)
            documented[source, name] += 1

    missing = expected - documented
    extra = documented - expected
    assert not missing, f"Missing plan entries: {sorted(missing.elements())}"
    assert not extra, f"Stale or duplicate plan entries: {sorted(extra.elements())}"
