"""``tests/quarantine.yaml``: the tests that are flaky or must not run, and why.

This module only reads the file, and no test run writes it. It changes only in a pull request
that a person merges: written by hand, proposed by the quarantine bot (tools/quarantine_bot/),
which only adds a flaky entry or moves one to skip, or proposed by the flaky-test agent
(tools/flaky_agent/), which only removes an entry, together with a proven fix.

Their jobs that can write use this module too: it must import neither pytest nor test
code that does.
"""

from __future__ import annotations

import ast
import datetime
import re
from enum import StrEnum
from pathlib import Path
from typing import Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

ISSUE_LINK_RE: Final = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/issues/\d+")
LINK_RE: Final = re.compile(r"https://\S+")


class QuarantineError(Exception):
    pass


class QuarantineState(StrEnum):
    FLAKY = "flaky"
    SKIP = "skip"


class QuarantineEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    test: str
    """A pytest node id from the repository root. Without ``[...]`` it covers every case of a
    parametrized test."""
    state: QuarantineState
    date: datetime.date
    reason: str
    links: tuple[str, ...] = Field(min_length=1)

    @field_validator("reason")
    @classmethod
    def _reason_is_said(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the reason is empty")
        return value.strip()

    @field_validator("links")
    @classmethod
    def _links_are_urls(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not all(LINK_RE.fullmatch(link) for link in value):
            raise ValueError("every link must be an https URL")
        return value

    @model_validator(mode="after")
    def _a_skip_has_an_issue(self) -> QuarantineEntry:
        if self.state is QuarantineState.SKIP and self.issue is None:
            raise ValueError("a skip needs a GitHub issue link")
        return self

    @property
    def issue(self) -> str | None:
        return next((link for link in self.links if ISSUE_LINK_RE.fullmatch(link)), None)


class _QuarantineFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    entries: tuple[QuarantineEntry, ...]


def load_quarantine(path: Path, root: Path) -> tuple[QuarantineEntry, ...]:
    """The validated entries. ``QuarantineError`` lists every problem: a bad entry, a test
    listed twice, or an id that names no test under ``root``."""
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        entries = _QuarantineFile.model_validate(document).entries
    except (OSError, yaml.YAMLError) as exc:
        raise QuarantineError(f"cannot read {path}: {type(exc).__name__}") from None
    except ValidationError as exc:
        problems = [
            f"{'.'.join(map(str, error['loc'])) or '<file>'}: {error['msg']}"
            for error in exc.errors(include_url=False)
        ]
        raise QuarantineError(f"invalid {path.name}: " + "; ".join(problems)) from None
    ids = [entry.test for entry in entries]
    problems = [f"listed twice: {test}" for test in sorted(set(ids)) if ids.count(test) > 1]
    problems += [f"unknown test: {test}" for test in ids if not _test_exists(root, test)]
    if problems:
        raise QuarantineError(
            f"invalid {path.name}: " + "; ".join(problems) + ". Fix or remove the entry."
        )
    return entries


def _test_exists(root: Path, test_id: str) -> bool:
    """True if the file defines the function. Read from the source, so the answer does not
    depend on which tests this run selected. A parametrized case (``[...]``) is checked
    against the collected tests by the selection plugin."""
    file, _, qualified = test_id.partition("[")[0].partition("::")
    path = root / file
    if not qualified or path.suffix != ".py" or not path.is_file():
        return False
    body: list[ast.stmt] = ast.parse(path.read_bytes()).body
    *classes, function = qualified.split("::")
    for name in classes:
        found = next((n for n in body if isinstance(n, ast.ClassDef) and n.name == name), None)
        if found is None:
            return False
        body = found.body
    return any(
        isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == function
        for node in body
    )
