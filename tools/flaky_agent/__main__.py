"""The agent's parts by hand, without a model. Needs the E2E stack (make e2e-up).

    make flaky-agent DO=build        build the test container's image
    make flaky-agent DO=reproduce TEST=<id>   run the test until it has failed 3 times
    make flaky-agent DO=prove TEST=<id> MODE=load RUNS_TO_THIRD_FAILURE=12
    make flaky-agent DO=guard        read the uncommitted diff, as the agent's own is read
    make flaky-agent DO=static       mypy and the boundary tests, in the container

What it prints can hold a test's error message: nothing here is for a public log yet.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.e2e_stack import ROOT, StackError
from tools.flaky_agent.guard import DiffError, changes_since, judged, problems_in, ruff_problems
from tools.flaky_agent.runs import (
    Mode,
    Reproduction,
    RunError,
    SandboxRuns,
    prove,
    reproduce,
    static_problems,
)
from tools.flaky_agent.sandbox import Sandbox, SandboxError


def _guard() -> int:
    changes = changes_since(ROOT)
    problems = problems_in(changes) or ruff_problems(ROOT, [change.path for change in changes])
    for problem in problems:
        print(f"refused: {problem}")
    if problems:
        return 1
    for item in judged(changes):
        print(f"to judge{' (checks)' if item.checks else ''}: {item.path} {item.where}")
        print("".join(f"  - {text}\n" for text in item.removed), end="")
        print("".join(f"  + {text}\n" for text in item.added), end="")
    return 0


def _runs(sandbox: Sandbox, test: str) -> SandboxRuns:
    entries = load_quarantine(ROOT / "tests/quarantine.yaml", ROOT)
    return SandboxRuns(sandbox, test, ROOT, frozenset(entry.test for entry in entries))


def _reproduce(sandbox: Sandbox, test: str) -> int:
    with sandbox.network():
        found = reproduce(_runs(sandbox, test))
    for error in found.errors:
        print(f"error: {error}")
    if found.mode is None:
        print(f"not reproduced in {found.runs} runs")
        return 1
    print(f"reproduced: {found.mode}, run {found.runs}; a proof is {found.proof_runs} green runs")
    return 0


def _prove(sandbox: Sandbox, test: str, env: Mapping[str, str]) -> int:
    found = Reproduction(Mode(env["MODE"]), int(env["RUNS_TO_THIRD_FAILURE"]), ())
    with sandbox.network():
        streak = prove(_runs(sandbox, test), found)
    for other in sorted(streak.others_failed):
        print(f"also failed: {other}")
    print(streak.problem or f"proven: {streak.green} green runs")
    return 0 if streak.held else 1


def _static(sandbox: Sandbox) -> int:
    problem = static_problems(sandbox, ROOT)
    print(problem or "the static checks passed")
    return 1 if problem else 0


def main(env: Mapping[str, str]) -> int:
    action, test = env.get("DO", ""), env.get("TEST", "")
    sandbox = Sandbox()
    try:
        match action:
            case "build":
                sandbox.build()
                return 0
            case "guard":
                return _guard()
            case "static":
                return _static(sandbox)
            case "reproduce":
                return _reproduce(sandbox, test)
            case "prove":
                return _prove(sandbox, test, env)
        print(__doc__, file=sys.stderr)
        return 2
    except KeyError as error:
        print(f"flaky-agent: set {error.args[0]}", file=sys.stderr)
    except (StackError, SandboxError, RunError, DiffError, QuarantineError, ValueError) as error:
        print(f"flaky-agent: {error}", file=sys.stderr)
    except subprocess.TimeoutExpired:
        print("flaky-agent: Docker did not answer in time", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(os.environ))
