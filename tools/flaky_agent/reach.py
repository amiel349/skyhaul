"""Which files a Claude session may touch, asked before every tool call.

The checkout holds no secret (``workspace``), but the machine it lies on does. So every path is
resolved, links included, and must end inside the checkout. What is not understood is refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from tools.flaky_agent.guard import PAGE_OBJECT, TEST_FILE

READING: Final = ("Read", "Grep", "Glob")
EDITING: Final = "Edit"
ANSWERING: Final = "StructuredOutput"
"""How a session gives its answer. It touches no file."""

_INPUTS: Final = {
    "Read": frozenset({"file_path", "offset", "limit", "pages"}),
    "Grep": frozenset(
        {"pattern", "path", "glob", "type", "output_mode", "head_limit", "offset", "multiline",
         "context", "-i", "-n", "-o", "-A", "-B", "-C"}
    ),
    "Glob": frozenset({"pattern", "path"}),
    "Edit": frozenset({"file_path", "old_string", "new_string", "replace_all"}),
}  # fmt: skip
"""All that each tool takes today. A new input could be a new way to name a file."""


@dataclass(frozen=True)
class Reach:
    root: Path
    may_edit: bool = False

    def refusal(self, tool: str, given: Mapping[str, Any]) -> str | None:
        """Why the call is refused, in words for the model, or ``None``."""
        if tool == ANSWERING:
            return None
        if tool not in _INPUTS or (tool == EDITING and not self.may_edit):
            return f"{tool} is not available"
        if unknown := given.keys() - _INPUTS[tool]:
            return f"{tool} does not take {min(unknown)} here"
        named = given.get("file_path" if tool in ("Read", "Edit") else "path")
        if named is None and tool in ("Read", "Edit"):
            return "file_path is missing"
        # Grep's own pattern is a regular expression over contents, not a path.
        pattern = given.get({"Grep": "glob", "Glob": "pattern"}.get(tool, ""))
        if pattern is not None and _leaves(pattern):
            return "a pattern must be relative and stay inside the checkout"
        return self._refused_path(named, editing=tool == EDITING) if named is not None else None

    def _refused_path(self, named: object, *, editing: bool) -> str | None:
        if not isinstance(named, str) or "\0" in named or named.startswith("~"):
            return "not a path"
        root = self.root.resolve()
        try:
            path = (root / named).resolve()
        except (OSError, RuntimeError):
            return "the path cannot be resolved"
        if not path.is_relative_to(root):
            return "only files inside the checkout can be used"
        inside = path.relative_to(root)
        if any(part == ".git" or part.startswith(".env") for part in inside.parts):
            return "this file is not for you"
        if editing and not (
            TEST_FILE.fullmatch(inside.as_posix()) or PAGE_OBJECT.fullmatch(inside.as_posix())
        ):
            return (
                "only tests/e2e/{api,ui}/test_*.py and page objects in "
                "tests/e2e/ui/infra/{pages,panels,widgets} can be edited"
            )
        if editing and not path.is_file():
            return "only a file that exists can be edited"
        return None


def _leaves(pattern: object) -> bool:
    if not isinstance(pattern, str) or "\0" in pattern:
        return True
    # Also inside braces, where a shell-like glob can hide them: {/etc,x}, {..,x}/y.
    return ".." in pattern or re.search(r"(?:^|[{,!])[/~]", pattern) is not None
