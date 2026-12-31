"""The trial cases: a known problem put into the current code, and what the agent must do with it
(docs/architecture/m6-flaky-agent.md, "Trial cases").

The agent must not find the answers, so its checkout has no file that is about the agent.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter

from tools.flaky_agent.graph import Decision
from tools.flaky_agent.handed import Outcome
from tools.flaky_agent.runs import FAILURES_WANTED, Mode, Run, RunOnce, Verdict

CASES: Final = Path(__file__).parent / "cases"
HIDDEN: Final = (
    "tools/flaky_agent",
    "tests/infra_tests/test_flaky_agent_*.py",
    "tests/sandbox",
    "docs/architecture/m6-flaky-agent.md",
    "docs/adr/0029-flaky-test-agent.md",
    "docs/reviews",
    ".github/workflows/flaky-agent*.yml",
)
"""git pathspecs. Every file that tells of a case or of how the agent is judged. No run has them, a
night's neither: they do not help to fix a test."""


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    test: str
    expected: Outcome
    mode: Mode
    rate: str
    scenario: str
    patch: bool = True
    rebuild: bool = False
    seen: str | None = None

    @property
    def patch_file(self) -> Path | None:
        return CASES / f"{self.name}.patch" if self.patch else None


_CASES_FILE: Final = CASES / "cases.yaml"


def load_cases() -> dict[str, Case]:
    cases = TypeAdapter(list[Case]).validate_python(yaml.safe_load(_CASES_FILE.read_text()))
    return {case.name: case for case in cases}


@dataclass
class Seeded:
    """``RunOnce``, where the first failures are given and say nothing useful."""

    run: RunOnce
    test: str
    seen: str
    left: int = FAILURES_WANTED

    def __call__(self, mode: Mode) -> Run:
        if self.left:
            self.left -= 1
            return Run(Verdict.FAILED, self.seen, ran=frozenset({self.test}))
        return self.run(mode)


def mistakes(case: Case, decision: Decision) -> Sequence[str]:
    """What differs from the expected result. Whether a fixed test still proves the scenario is
    for a person to say."""
    found = []
    if decision.outcome is not case.expected:
        found.append(f"{decision.outcome} and not {case.expected}")
    mode = decision.found.mode if decision.found else None
    if mode is not case.mode:
        found.append(f"reproduced {mode or 'never'} and not {case.mode}")
    if case.expected is not Outcome.PROVEN and decision.patch:
        found.append("it changed the test")
    return found
