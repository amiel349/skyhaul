"""Running a test again and again: to see it fail, and to prove that a fix holds.

A run counts for something only if its results file is complete and agrees with the exit code
of the process. Everything else is ``BROKEN``: never green, and never a reproduction.

How many runs prove a fix, and why, is in docs/architecture/m6-flaky-agent.md.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from tests.infra.policy.results import MAX_ERROR_LENGTH, Outcome, RunResults
from tests.infra.policy.selection import RunSet
from tools.flaky_agent.sandbox import RESULTS, Finished, Sandbox

FAILURES_WANTED: Final = 3
REPRODUCE_RUNS: Final = {"alone": 30, "load": 60}
CHECK_RUNS: Final = 10
MIN_PROOF_RUNS: Final = 20
EXTRA_LOAD_RUNS: Final = 5
"""After a proof alone: the same fix beside the rest of the suite."""
WORKERS: Final = 4
SUITES: Final = ("tests/e2e/api", "tests/e2e/ui")
BOUNDARY_TESTS: Final = tuple(
    f"tests/infra_tests/test_{name}.py"
    for name in (
        "test_code_boundaries",
        "locator_boundaries",
        "layers",
        "no_try_in_tests",
        "responses_are_read",
        "e2e_plans",
    )
)
"""The rules of test code that the repository already checks (.claude/skills/e2e-tests)."""
TIMEOUTS: Final = {"alone": 180.0, "load": 600.0}
"""Seconds. Well above a normal run: the tests have timeouts of their own."""
STATIC_TIMEOUT: Final = 300.0
TEST_ID: Final = re.compile(r"tests/e2e/(?:api|ui)/test_\w+\.py(?:::\w+){1,2}(?:\[[^\n]{1,200}\])?")
MAX_ID_LENGTH: Final = 400


class RunError(Exception):
    """The runs say nothing about the test: the stack or the container is broken."""


class Mode(StrEnum):
    ALONE = "alone"
    LOAD = "load"
    """Beside the whole suite."""


class Verdict(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    BROKEN = "broken"


@dataclass(frozen=True)
class Run:
    """One run, as seen from the test that is worked on."""

    verdict: Verdict
    error: str | None = None
    """The first error of a failed run, redacted by the framework, or why a run is broken."""
    ran: frozenset[str] = frozenset()
    others_failed: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Reproduction:
    mode: Mode | None
    """The mode that failed often enough, or ``None``: not reproduced."""
    runs: int
    errors: tuple[str, ...]
    ran: frozenset[str] = frozenset()
    others_failed: frozenset[str] = frozenset()
    """Tests that already failed beside this one without the fix."""

    @property
    def proof_runs(self) -> int:
        return proof_runs(self.runs)


@dataclass(frozen=True)
class Streak:
    """Runs that must all be green, up to the first that is not."""

    wanted: int
    green: int
    problem: str | None
    others_failed: frozenset[str] = frozenset()
    """Other tests that failed without refusing the fix, for the person who merges."""
    repeated: int = 0
    """Broken runs that were done again."""
    broken: bool = False
    """It ended at a second broken run. That can be the fix, which hangs, or the machine."""

    @property
    def held(self) -> bool:
        return self.green == self.wanted and self.problem is None


RunOnce = Callable[[Mode], Run]
"""Runs the test once. The graph wraps it to stop at the time limit."""


def proof_runs(runs_to_third_failure: int) -> int:
    """1.5 x (N - 1): the failure rate is estimated as 2/(N - 1), and three over that rate green
    runs in a row happen by luck about once in 20."""
    return max(MIN_PROOF_RUNS, math.ceil(1.5 * (runs_to_third_failure - 1)))


def reproduce(run: RunOnce) -> Reproduction:
    """Runs the unchanged test until it has failed 3 times: alone, then under load."""
    errors: list[str] = []
    for mode in (Mode.ALONE, Mode.LOAD):
        failures = 0
        ran: set[str] = set()
        others: set[str] = set()
        for number in range(1, REPRODUCE_RUNS[mode] + 1):
            result = run(mode)
            if result.verdict is Verdict.BROKEN:
                raise RunError(f"run {number} ({mode}) says nothing: {result.error}")
            ran |= result.ran
            others |= result.others_failed
            if result.verdict is Verdict.FAILED:
                failures += 1
                errors.append(result.error or "no message")
            if failures == FAILURES_WANTED:
                return Reproduction(mode, number, tuple(errors), frozenset(ran), frozenset(others))
    return Reproduction(None, sum(REPRODUCE_RUNS.values()), tuple(errors))


def check(run: RunOnce, found: Reproduction) -> Streak:
    """The first look at a fix: is it worth a review?"""
    return _streak(run, _mode_of(found), CHECK_RUNS, found)


def prove(run: RunOnce, found: Reproduction) -> Streak:
    """The proof of the final diff. Once a night: a second try would double the luck."""
    mode = _mode_of(found)
    proof = _streak(run, mode, found.proof_runs, found)
    if mode is Mode.LOAD or not proof.held:
        return proof
    beside = _streak(run, Mode.LOAD, EXTRA_LOAD_RUNS, None)
    return Streak(
        proof.wanted + beside.wanted,
        proof.green + beside.green,
        beside.problem,
        proof.others_failed | beside.others_failed,
        proof.repeated + beside.repeated,
        beside.broken,
    )


def _mode_of(found: Reproduction) -> Mode:
    if found.mode is None:
        raise ValueError("a failure that was not reproduced cannot be proven fixed")
    return found.mode


def _streak(run: RunOnce, mode: Mode, wanted: int, before: Reproduction | None) -> Streak:
    known = before.others_failed if before else frozenset()
    failed: set[str] = set()
    repeated = 0
    for number in range(1, wanted + 1):
        result = run(mode)
        if result.verdict is Verdict.BROKEN and not repeated:
            # Once in a streak: a fix that hangs now and then must not pass for a bad machine.
            repeated = 1
            result = run(mode)
        problem = _problem_in(result, before)
        # Once can be that test's own flakiness, which would refuse most good fixes in a long
        # proof. Twice is held against the fix, because page objects are shared.
        if again := sorted((result.others_failed & failed) - known):
            problem = problem or f"another test failed twice, and not before the fix: {again[0]}"
        failed |= result.others_failed
        if problem:
            said = f"run {number} of {wanted} ({mode}): {problem}"
            broken = result.verdict is Verdict.BROKEN
            return Streak(wanted, number - 1, said, frozenset(failed), repeated, broken)
    return Streak(wanted, wanted, None, frozenset(failed), repeated)


def _problem_in(result: Run, before: Reproduction | None) -> str | None:
    if result.verdict is not Verdict.PASSED:
        return f"{result.verdict}: {result.error}"
    if before and (gone := sorted(before.ran - result.ran)):
        return f"a test that ran before the fix did not run: {gone[0]}"
    return None


@dataclass(frozen=True)
class SandboxRuns:
    """``RunOnce`` in the test container, on the checkout as it is at that moment."""

    sandbox: Sandbox
    test: str
    checkout: Path
    quarantined: frozenset[str] = frozenset()
    """The entries of quarantine.yaml. Those tests are expected to fail beside this one."""
    log: Callable[[str], None] = field(default=print)

    def __post_init__(self) -> None:
        if not TEST_ID.fullmatch(self.test) or len(self.test) > MAX_ID_LENGTH:
            raise ValueError("not the id of an E2E test")

    def __call__(self, mode: Mode) -> Run:
        finished = self.sandbox.run(
            command(self.test, mode), timeout=TIMEOUTS[mode], checkout=self.checkout
        )
        result = read_run(finished, self.test, self.quarantined)
        self.log(f"flaky-agent: {mode} run {result.verdict}")
        return result


def command(test: str, mode: Mode) -> list[str]:
    options = ["-p", "no:cacheprovider", "--skyhaul-set=all", f"--skyhaul-results={RESULTS}"]
    if mode is Mode.ALONE:
        return ["pytest", *options, test]
    return ["pytest", *options, "-n", str(WORKERS), "--dist", "loadgroup", *SUITES]


def static_problems(sandbox: Sandbox, checkout: Path) -> str | None:
    """The end of the output of the first static check that fails, or ``None``. In the container
    too: the boundary tests import test code, and mypy loads plugins."""
    checks = (
        ["mypy", "--cache-dir=/tmp/mypy", "tests/e2e"],
        ["pytest", "-q", "-p", "no:cacheprovider", *BOUNDARY_TESTS],
    )
    for check in checks:
        done = sandbox.run(check, timeout=STATIC_TIMEOUT, checkout=checkout, with_stack=False)
        if done.exit_code != 0:
            return done.output
    return None


def read_run(finished: Finished, test: str, quarantined: frozenset[str] = frozenset()) -> Run:
    """What the run says about ``test``. The file comes from code nobody has read, so any
    disagreement in it makes the run broken."""
    if finished.exit_code is None:
        return Run(Verdict.BROKEN, "the run was stopped at its time limit")
    if finished.results is None:
        return Run(Verdict.BROKEN, f"exit code {finished.exit_code} without a results file")
    try:
        results = RunResults.model_validate_json(finished.results)
    except ValidationError:
        return Run(Verdict.BROKEN, "the results file is not valid")
    outcomes = {entry.test: entry.outcome for entry in results.tests}
    failed = {name for name, outcome in outcomes.items() if outcome is Outcome.FAILED}
    if (
        results.exit_status != finished.exit_code
        or results.run_set is not RunSet.ALL
        or results.retries_enabled
        or len(outcomes) != len(results.tests)
        or any(len(name) > MAX_ID_LENGTH for name in outcomes)
        or Outcome.FLAKY in outcomes.values()
        # 0: all passed. 1: some failed. Anything else is a run that did not finish.
        or finished.exit_code != (1 if failed else 0)
    ):
        return Run(Verdict.BROKEN, f"exit code {finished.exit_code} and the results disagree")
    targets = {name for name in outcomes if name == test or name.startswith(f"{test}[")}
    ran = frozenset(name for name, outcome in outcomes.items() if outcome is not Outcome.SKIPPED)
    if not targets or not targets <= ran:
        return Run(Verdict.BROKEN, "the test did not run")
    others = frozenset(
        name for name in failed - targets if not {name, name.partition("[")[0]} & quarantined
    )
    if not targets & failed:
        return Run(Verdict.PASSED, None, ran, others)
    errors = [e.first_error for e in results.tests if e.test in targets & failed and e.first_error]
    error = errors[0][:MAX_ERROR_LENGTH] if errors else None
    return Run(Verdict.FAILED, error, ran, others)
