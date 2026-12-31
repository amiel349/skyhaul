"""The agent, and its parts by hand. Needs the E2E stack (make e2e-up).

    make flaky-agent DO=build        build the test container's image
    make flaky-agent DO=reproduce TEST=<id>   run the test until it has failed 3 times
    make flaky-agent DO=prove TEST=<id> MODE=load RUNS_TO_THIRD_FAILURE=12
    make flaky-agent DO=guard        read the uncommitted diff, as the agent's own is read
    make flaky-agent DO=static       mypy and the boundary tests, in the container

With Claude, on the owner's subscription (CLAUDE_CODE_OAUTH_TOKEN). Both use its limits:

    make flaky-agent DO=fix TEST=<id>         work on one test, from the last commit
    make flaky-agent DO=trial CASE=<name>     the same on a trial case, and compare
    make flaky-agent DO=cases                 the names of the trial cases

Both write e2e-results/flaky-agent/decision.json. Exit code 1: a mistake in a trial.

What it prints can hold a test's error message: nothing here is for a public log yet.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from tests.infra.artifacts.leak_check import UnsafeArtifact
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

if TYPE_CHECKING:
    from tools.flaky_agent.trial import Case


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


def _fix(sandbox: Sandbox, test: str, case: Case | None) -> int:
    # Here, because only these actions need LangGraph and the Agent SDK.
    from tools.flaky_agent.claude import credential_in
    from tools.flaky_agent.model import CredentialRefusedError
    from tools.flaky_agent.night import DECISION_FILE, redactor_for, work_on, write_decision
    from tools.flaky_agent.trial import mistakes

    if not credential_in():
        print("flaky-agent: set CLAUDE_CODE_OAUTH_TOKEN, and no API key", file=sys.stderr)
        return 2
    redactor = redactor_for(sandbox.settings())
    _tell_the_job("worked=yes")
    try:
        decision = work_on(test, sandbox, redactor, case=case)
    except CredentialRefusedError:
        # The red job is the message, and the night does not count against the test.
        _tell_the_job("worked=")
        raise
    write_decision(decision, redactor)
    # On CI this log is public: what the model wrote is in the file only.
    print(
        f"{decision.outcome}: {decision.attempts} attempts, {decision.cost_usd:.2f} USD at API "
        f"prices. See {DECISION_FILE.relative_to(ROOT)}"
    )
    if case is None:
        return 0
    found = mistakes(case, decision)
    for mistake in found:
        print(f"mistake: {mistake}")
    print(f"for a person to compare: {case.scenario}")
    return 1 if found else 0


def _tell_the_job(output: str) -> None:
    """For the job that writes: whether to leave a comment, also if this one breaks later."""
    if file := os.environ.get("GITHUB_OUTPUT"):
        with Path(file).open("a", encoding="utf-8") as outputs:
            outputs.write(f"{output}\n")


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
            case "fix":
                return _fix(sandbox, test, None)
            case "trial" | "cases":
                from tools.flaky_agent.trial import load_cases

                cases = load_cases()
                if action == "cases":
                    print("\n".join(cases))
                    return 0
                case = cases[env["CASE"]]
                return _fix(sandbox, case.test, case)
        print(__doc__, file=sys.stderr)
        return 2
    except KeyError as error:
        print(f"flaky-agent: set {error.args[0]}, or it is not known", file=sys.stderr)
    except (StackError, SandboxError, RunError, DiffError, QuarantineError, ValueError) as error:
        print(f"flaky-agent: {error}", file=sys.stderr)
    except UnsafeArtifact:
        print("flaky-agent: the decision may hold a credential, so it was not written")
    except subprocess.TimeoutExpired:
        print("flaky-agent: Docker did not answer in time", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(os.environ))
