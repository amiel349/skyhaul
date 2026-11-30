"""The code in the ``e2e-tests`` skill is copied by whoever writes the next test, so it must
not rot: every Python block parses, and what it imports from the framework exists."""

from __future__ import annotations

import ast
import importlib
import re

import pytest

from tests.infra_tests.conftest import REPOSITORY

SKILL = REPOSITORY / ".claude/skills/e2e-tests/SKILL.md"
BLOCKS = re.findall(r"^```python\n(.*?)^```$", SKILL.read_text(), flags=re.MULTILINE | re.DOTALL)


def test_the_check_finds_the_blocks() -> None:
    assert len(BLOCKS) >= 10


@pytest.mark.parametrize("block", BLOCKS, ids=[f"block-{n}" for n in range(len(BLOCKS))])
def test_a_python_block_of_the_skill_parses_and_imports_what_exists(block: str) -> None:
    for node in ast.walk(ast.parse(block)):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests."):
            module = importlib.import_module(node.module or "")
            assert [a.name for a in node.names if not hasattr(module, a.name)] == []
