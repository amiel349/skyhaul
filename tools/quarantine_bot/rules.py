"""The decision: which tests enter quarantine and which entries move to skip. No input or
output, and every count is a count of workflow runs.

A test id is accepted only if it is exactly one that pytest collects from the checked-out
code, ``[case]`` included, and is made of plain characters. So a text that reaches the file,
an issue or the log is what one of the repository's own tests is called.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from typing import Final

from tests.infra.policy.quarantine import QuarantineEntry, QuarantineState
from tests.infra.policy.results import Outcome, ResultEntry
from tests.infra.policy.selection import RunSet
from tools.quarantine_bot.decision import (
    MAX_CHANGES,
    MAX_FAILING,
    MAX_RUN_LINKS,
    Addition,
    Decision,
    Failing,
    Move,
    is_plain_test_id,
)
from tools.quarantine_bot.evidence import Observation

FLAKY_RUNS_TO_QUARANTINE: Final = 3
FAILED_RUNS_TO_SKIP: Final = 3
FAILED_RUNS_TO_REPORT: Final = 3

CountsFor = Callable[[str, str], bool]
"""(commit a run tested, test id of a result or of an entry) -> may the run count for it?"""


@dataclass(frozen=True)
class _Seen:
    """One accepted test's result in one run."""

    observation: Observation
    result: ResultEntry


def decide(
    observations: Collection[Observation],
    entries: Collection[QuarantineEntry],
    known_tests: Collection[str],
    counts_for: CountsFor,
) -> Decision:
    accepted = frozenset(t for t in known_tests if is_plain_test_id(t))
    additions, failing, main_notes = _main_runs(observations, entries, accepted, counts_for)
    moves, flaky_notes = _moves(observations, entries, accepted, counts_for)
    notes = [*_ignored(observations, accepted), *main_notes, *flaky_notes]
    kept_moves = moves[:MAX_CHANGES]
    kept_additions = additions[: MAX_CHANGES - len(kept_moves)]
    kept_failing = failing[:MAX_FAILING]
    if unread := len(failing) - len(kept_failing):
        notes.append(f"{unread} more failing test(s) are left out of this decision")
    if waiting := len(moves) + len(additions) - len(kept_moves) - len(kept_additions):
        notes.append(f"{waiting} more change(s) wait: one proposal holds {MAX_CHANGES}")
    return Decision(tuple(kept_additions), tuple(kept_moves), tuple(notes), tuple(kept_failing))


def _main_runs(
    observations: Collection[Observation],
    entries: Collection[QuarantineEntry],
    accepted: Collection[str],
    counts_for: CountsFor,
) -> tuple[list[Addition], list[Failing], list[str]]:
    listed = {entry.test for entry in entries}
    flaky: dict[str, set[int]] = {}
    failed: dict[str, set[int]] = {}
    for seen in _seen(observations, RunSet.MAIN, accepted):
        test = seen.result.test
        if not listed.isdisjoint(_keys(test)):
            continue
        if not counts_for(seen.observation.head_sha, test):
            continue
        if seen.result.outcome is Outcome.FLAKY:
            flaky.setdefault(test, set()).add(seen.observation.run_id)
        elif seen.result.outcome is Outcome.FAILED:
            failed.setdefault(test, set()).add(seen.observation.run_id)
    additions, notes = [], []
    for test, runs in sorted(flaky.items()):
        if len(runs) >= FLAKY_RUNS_TO_QUARANTINE:
            additions.append(Addition(test, _newest(runs), len(runs), len(failed.get(test, ()))))
        else:
            notes.append(
                f"{test}: flaky in {len(runs)} run(s) of main, "
                f"{FLAKY_RUNS_TO_QUARANTINE} are needed"
            )
    added = {addition.test for addition in additions}
    failing = [
        Failing(test, _newest(runs), len(runs))
        for test, runs in sorted(failed.items())
        if len(runs) >= FAILED_RUNS_TO_REPORT and test not in added
    ]
    return additions, failing, notes


def _moves(
    observations: Collection[Observation],
    entries: Collection[QuarantineEntry],
    accepted: Collection[str],
    counts_for: CountsFor,
) -> tuple[list[Move], list[str]]:
    failures = [
        seen
        for seen in _seen(observations, RunSet.FLAKY, accepted)
        if seen.result.outcome is Outcome.FAILED
    ]
    moves, notes = [], []
    for entry in sorted(entries, key=lambda e: e.test):
        if entry.state is not QuarantineState.FLAKY:
            continue
        # An entry without [case] covers every case: one run counts once for it.
        runs = {
            seen.observation.run_id
            for seen in failures
            if entry.test in _keys(seen.result.test)
            # Asked about the case that was observed, which covers the entry too: a person's
            # change of a case's own entry restarts that case, even under an entry for all.
            and counts_for(seen.observation.head_sha, seen.result.test)
        }
        if len(runs) >= FAILED_RUNS_TO_SKIP:
            moves.append(Move(entry.test, _newest(runs), len(runs), entry.links))
        elif runs:
            notes.append(
                f"{entry.test}: failed in {len(runs)} run(s) of the flaky job, "
                f"{FAILED_RUNS_TO_SKIP} are needed"
            )
    # Flaky by a marker on the test: the bot moves entries of the file only.
    listed = {entry.test for entry in entries}
    unlisted: dict[str, set[int]] = {}
    for seen in failures:
        test = seen.result.test
        if listed.isdisjoint(_keys(test)) and counts_for(seen.observation.head_sha, test):
            unlisted.setdefault(test, set()).add(seen.observation.run_id)
    notes += [
        f"{test}: failed in {len(runs)} run(s) of the flaky job but has no entry in the "
        "quarantine file; a person decides"
        for test, runs in sorted(unlisted.items())
        if len(runs) >= FAILED_RUNS_TO_SKIP
    ]
    return moves, notes


def _keys(test: str) -> set[str]:
    """The entries that cover a test: its own, and the one for all its cases."""
    return {test, test.partition("[")[0]}


def _seen(
    observations: Collection[Observation], run_set: RunSet, accepted: Collection[str]
) -> Iterator[_Seen]:
    for observation in observations:
        if observation.run_set is run_set:
            for result in observation.results.tests:
                if result.test in accepted:
                    yield _Seen(observation, result)


def _ignored(observations: Collection[Observation], accepted: Collection[str]) -> list[str]:
    """How many results name no accepted test. Their ids are not repeated."""
    notes = []
    for observation in observations:
        count = sum(r.test not in accepted for r in observation.results.tests)
        if count:
            notes.append(
                f"run {observation.run_id}: ignored {count} {observation.run_set.value} "
                "result(s) that name no test of the checked-out code"
            )
    return notes


def _newest(runs: Collection[int]) -> tuple[int, ...]:
    return tuple(sorted(runs, reverse=True)[:MAX_RUN_LINKS])
