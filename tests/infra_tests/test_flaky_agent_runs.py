"""The flaky-test agent's runs: what counts as failed, green or broken, and when to stop."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

import pytest

from tools.flaky_agent.runs import (
    Mode,
    Reproduction,
    Run,
    RunError,
    SandboxRuns,
    Verdict,
    check,
    command,
    proof_runs,
    prove,
    read_run,
    reproduce,
)
from tools.flaky_agent.sandbox import Finished, Sandbox

TEST = "tests/e2e/api/test_drones.py::TestDrones::test_one"
OTHER = "tests/e2e/ui/test_alerts.py::TestAlerts::test_two"
GREEN = Run(Verdict.PASSED, ran=frozenset({TEST}))
RED = Run(Verdict.FAILED, "call: boom", ran=frozenset({TEST}))


class Scripted:
    """Answers each run from a list, then always with the last answer. Keeps the modes."""

    def __init__(self, runs: Iterable[Run]) -> None:
        self._runs = list(runs)
        self.modes: list[Mode] = []

    def __call__(self, mode: Mode) -> Run:
        self.modes.append(mode)
        return self._runs.pop(0) if len(self._runs) > 1 else self._runs[0]


def _entry(test: str = TEST, outcome: str = "passed", **changed: Any) -> dict[str, Any]:
    error = "call: boom" if outcome == "failed" else None
    return {"test": test, "outcome": outcome, "attempts": 1, "quarantine": None,
            "first_error": error, **changed}  # fmt: skip


def _finished(*tests: dict[str, Any], code: int = 0, **changed: Any) -> Finished:
    document = {"schema_version": 1, "run_set": "all", "retries_enabled": False,
                "exit_status": code, "finished_at": datetime.now(UTC).isoformat(),
                "summary": {}, "flaky": [], "tests": list(tests), **changed}  # fmt: skip
    return Finished(code, json.dumps(document).encode(), "")


def _found(mode: Mode = Mode.ALONE, runs: int = 3, **changed: Any) -> Reproduction:
    return Reproduction(mode, runs, ("boom",) * 3, **{"ran": frozenset({TEST}), **changed})


# --- reading one run ------------------------------------------------------------------------


def test_a_run_is_read_from_the_side_of_the_test_that_is_worked_on() -> None:
    both_failed = _finished(_entry(outcome="failed"), _entry(OTHER, "failed"), code=1)
    other_failed = _finished(_entry(), _entry(OTHER, "failed"), code=1)
    ran = frozenset({TEST, OTHER})

    assert read_run(_finished(_entry()), TEST) == GREEN
    assert read_run(both_failed, TEST) == Run(Verdict.FAILED, "call: boom", ran, frozenset({OTHER}))
    assert read_run(other_failed, TEST) == Run(Verdict.PASSED, None, ran, frozenset({OTHER}))


def test_one_failing_case_of_a_parametrized_test_is_a_failure_of_the_test() -> None:
    finished = _finished(_entry(f"{TEST}[a]"), _entry(f"{TEST}[b]", "failed"), code=1)

    assert read_run(finished, TEST).verdict is Verdict.FAILED
    assert read_run(finished, f"{TEST}[a]").verdict is Verdict.PASSED


@pytest.mark.parametrize(
    "finished",
    [
        Finished(None, None, ""),
        Finished(0, None, ""),
        Finished(0, b"{}", ""),
        Finished(0, b"not json", ""),
        _finished(),
        _finished(_entry(OTHER)),
        _finished(_entry(outcome="skipped")),
        _finished(_entry(f"{TEST}[a]"), _entry(f"{TEST}[b]", "skipped")),
        _finished(_entry(), exit_status=1),
        _finished(_entry(outcome="failed")),
        _finished(_entry(), code=1),
        _finished(_entry(), code=2),
        _finished(_entry(), run_set="main"),
        _finished(_entry(), retries_enabled=True),
        _finished(_entry(outcome="flaky")),
        _finished(_entry(), _entry()),
        _finished(_entry(), _entry("x" * 500)),
        _finished(_entry(), surprise=1),
    ],
    ids=["stopped at the limit", "ended early without results", "empty results", "not JSON",
         "no tests", "another test only", "skipped", "one case skipped", "exit codes disagree",
         "failed with exit code 0", "passed with exit code 1", "interrupted", "another set",
         "with retries", "passed on a rerun", "listed twice", "an id too long",
         "an unknown field"],
)  # fmt: skip
def test_a_run_that_does_not_add_up_is_broken_and_never_green(finished: Finished) -> None:
    assert read_run(finished, TEST).verdict is Verdict.BROKEN


# --- reproducing ----------------------------------------------------------------------------


def test_reproducing_stops_at_the_third_failure_and_keeps_every_error() -> None:
    run = Scripted([RED, GREEN, RED, GREEN, GREEN, RED])

    found = reproduce(run)

    assert (found.mode, found.runs, found.errors) == (Mode.ALONE, 6, ("call: boom",) * 3)
    assert len(run.modes) == 6


def test_what_does_not_fail_alone_is_tried_under_load_and_counted_from_there() -> None:
    beside = Run(Verdict.PASSED, None, frozenset({TEST, OTHER}), frozenset({OTHER}))
    run = Scripted([RED, RED, *[GREEN] * 28, beside, RED, RED, RED])

    found = reproduce(run)

    assert (found.mode, found.runs, len(found.errors)) == (Mode.LOAD, 4, 5)
    assert found.others_failed == {OTHER}
    assert found.ran == {TEST, OTHER}


def test_a_test_that_hardly_fails_is_not_reproduced() -> None:
    run = Scripted([RED, RED, GREEN])

    found = reproduce(run)

    assert found.mode is None
    assert run.modes == [Mode.ALONE] * 30 + [Mode.LOAD] * 60


def test_a_broken_run_ends_the_reproduction_instead_of_counting_as_a_failure() -> None:
    with pytest.raises(RunError, match="run 2"):
        reproduce(Scripted([RED, Run(Verdict.BROKEN, "no results")]))


# --- proving --------------------------------------------------------------------------------


@pytest.mark.parametrize(("third_failure", "wanted"), [(3, 20), (14, 20), (15, 21), (60, 89)])
def test_the_rarer_the_failure_the_more_runs_prove_a_fix(third_failure: int, wanted: int) -> None:
    assert proof_runs(third_failure) == wanted


def test_a_proof_alone_ends_with_runs_beside_the_suite() -> None:
    run = Scripted([GREEN])

    streak = prove(run, _found(Mode.ALONE))

    assert streak.held
    assert run.modes == [Mode.ALONE] * 20 + [Mode.LOAD] * 5


def test_a_proof_under_load_is_all_under_load() -> None:
    run = Scripted([GREEN])

    assert prove(run, _found(Mode.LOAD, 15)).held
    assert run.modes == [Mode.LOAD] * 21


@pytest.mark.parametrize("judge", [check, prove])
def test_the_first_failure_ends_it(judge: Callable[..., Any]) -> None:
    run = Scripted([GREEN, RED, GREEN])

    streak = judge(run, _found())

    assert (streak.held, streak.green, len(run.modes)) == (False, 1, 2)


def test_a_proof_fails_on_the_last_run_beside_the_suite() -> None:
    streak = prove(Scripted([*[GREEN] * 24, RED]), _found(Mode.ALONE))

    assert (streak.held, streak.green) == (False, 24)


EVERYTHING = frozenset({TEST, OTHER})
ALL_GREEN = Run(Verdict.PASSED, None, EVERYTHING)
OTHER_RED = Run(Verdict.PASSED, None, EVERYTHING, frozenset({OTHER}))


def test_a_fix_must_not_lose_another_test() -> None:
    assert not check(Scripted([GREEN]), _found(Mode.LOAD, ran=EVERYTHING)).held


def test_another_test_that_fails_once_is_told_and_twice_refuses_the_fix() -> None:
    before = _found(Mode.LOAD, ran=EVERYTHING)

    once = check(Scripted([OTHER_RED, ALL_GREEN]), before)
    twice = check(Scripted([OTHER_RED, ALL_GREEN, OTHER_RED]), before)

    assert (once.held, once.others_failed) == (True, frozenset({OTHER}))
    assert (twice.held, twice.green) == (False, 2)
    assert twice.problem is not None
    assert twice.problem.endswith(f"another test failed twice, and not before the fix: {OTHER}")


def test_another_test_that_failed_before_the_fix_may_go_on_failing() -> None:
    before = _found(Mode.LOAD, ran=EVERYTHING, others_failed=frozenset({OTHER}))

    assert check(Scripted([OTHER_RED]), before).held


def test_after_a_proof_alone_the_same_holds_beside_the_suite() -> None:
    alone = [GREEN] * 20

    once = prove(Scripted([*alone, OTHER_RED, ALL_GREEN]), _found(Mode.ALONE))
    twice = prove(Scripted([*alone, OTHER_RED]), _found(Mode.ALONE))

    assert (once.held, once.others_failed) == (True, frozenset({OTHER}))
    assert (twice.held, twice.green) == (False, 21)


@pytest.mark.parametrize("name", [OTHER, f"{OTHER}[case]"])
def test_a_quarantined_test_may_fail_beside_this_one(name: str) -> None:
    finished = _finished(_entry(), _entry(name, "failed"), code=1)

    assert read_run(finished, TEST).others_failed == {name}
    assert read_run(finished, TEST, frozenset({OTHER})).others_failed == frozenset()


def test_nothing_is_proven_about_a_failure_nobody_saw() -> None:
    with pytest.raises(ValueError, match="not reproduced"):
        prove(Scripted([GREEN]), Reproduction(None, 90, ()))


# --- the command ----------------------------------------------------------------------------


def test_a_run_alone_takes_the_test_and_a_run_under_load_the_whole_suite() -> None:
    alone, load = command(TEST, Mode.ALONE), command(TEST, Mode.LOAD)

    assert alone[-1] == TEST
    assert "-n" not in alone
    assert load[-2:] == ["tests/e2e/api", "tests/e2e/ui"]
    assert load[load.index("-n") + 1] == "4"
    for argv in (alone, load):
        assert "--skyhaul-set=all" in argv
        assert "--skyhaul-retries" not in argv


@pytest.mark.parametrize(
    "test",
    ["", "-x", "tests/infra_tests/test_x.py::test_y", "tests/e2e/api/../test_x.py::test_y",
     "tests/e2e/api/test_x.py", f"{TEST}\n", f"{TEST}[a\nb]", f"{TEST} -x"],
)  # fmt: skip
def test_only_the_id_of_an_e2e_test_is_run(test: str, tmp_path: Any) -> None:
    with pytest.raises(ValueError, match="E2E test"):
        SandboxRuns(Sandbox(root=tmp_path), test, tmp_path)


def test_one_broken_run_of_a_streak_is_done_again() -> None:
    run = Scripted([GREEN, Run(Verdict.BROKEN, "no results"), GREEN])

    streak = check(run, _found())

    assert (streak.held, streak.repeated, streak.broken) == (True, 1, False)
    assert len(run.modes) == 11


def test_a_second_broken_run_ends_the_streak_however_far_apart_they_are() -> None:
    broken = Run(Verdict.BROKEN, "no results")
    run = Scripted([broken, GREEN, GREEN, broken, GREEN])

    streak = check(run, _found())

    assert (streak.held, streak.green, streak.broken) == (False, 2, True)
    assert streak.problem == "run 3 of 10 (alone): broken: no results"
