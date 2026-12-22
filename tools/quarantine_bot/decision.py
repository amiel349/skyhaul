"""The decision, and the form in which it passes from the job that makes it to the job that
writes it.

The two are separate jobs: the first installs the test dependencies and collects the tests,
and can only read; the second can write. So the writer takes what it receives as **untrusted
data**: a strict schema, limits on size and counts, test ids of plain characters, whole
numbers, and no free text. A move names an entry only; its links come from the file the
writer checked out.

Like everything the writer imports, this module must not import pytest or test code that
does.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tests.infra.policy.quarantine import ISSUE_LINK_RE, QuarantineEntry, QuarantineState
from tools.quarantine_bot.errors import BotError

WINDOW_DAYS: Final = 7
MAX_CHANGES: Final = 20
"""Of one proposal. More is more than a person reviews at once: the rest waits."""
MAX_RUN_LINKS: Final = 5
MAX_FAILING: Final = 100
"""Failing tests of one decision. Most have an issue already; the writer opens at most
MAX_CHANGES new ones."""
MAX_RUN_COUNT: Final = 10_000
MAX_TEST_ID_LENGTH: Final = 300
MAX_ENCODED_LENGTH: Final = 64_000
FORMAT_VERSION: Final = 1
# Nothing that could mention someone, break out of a code span or end an HTML comment.
PLAIN_TEST_ID: Final = re.compile(
    r"tests/e2e/(?:api|ui)/(?:\w+/)*\w+\.py(?:::\w+)+(?:\[[\w.\-]+\])?", re.ASCII
)


def is_plain_test_id(test: str) -> bool:
    return len(test) <= MAX_TEST_ID_LENGTH and PLAIN_TEST_ID.fullmatch(test) is not None


@dataclass(frozen=True)
class Addition:
    """main -> flaky: a new entry."""

    test: str
    runs: tuple[int, ...]
    """The newest runs in which it passed only after a rerun, newest first."""
    run_count: int
    failed_runs: int
    """In how many runs it failed every attempt: for the person who reviews."""


@dataclass(frozen=True)
class Move:
    """flaky -> skip, of an existing entry."""

    test: str
    runs: tuple[int, ...]
    """The newest runs of the flaky job in which it failed, newest first."""
    run_count: int
    links: tuple[str, ...]
    """The entry's own links."""

    @property
    def issue(self) -> str | None:
        """The issue the entry links to already, if it does."""
        return next((link for link in self.links if ISSUE_LINK_RE.fullmatch(link)), None)


@dataclass(frozen=True)
class Failing:
    """An issue only: the test stays where it is."""

    test: str
    runs: tuple[int, ...]
    """The newest runs of main in which it failed every attempt, newest first."""
    run_count: int


@dataclass(frozen=True)
class Decision:
    additions: tuple[Addition, ...]
    moves: tuple[Move, ...]
    notes: tuple[str, ...] = ()
    failing: tuple[Failing, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.additions or self.moves or self.failing)


# --- the form between the jobs -------------------------------------------------------------

_Number = Annotated[int, Field(ge=1, lt=10**18)]
_Count = Annotated[int, Field(ge=1, le=MAX_RUN_COUNT)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class _Change(_Strict):
    test: str
    runs: tuple[_Number, ...] = Field(min_length=1, max_length=MAX_RUN_LINKS)
    run_count: _Count

    @field_validator("test")
    @classmethod
    def _plain(cls, value: str) -> str:
        if not is_plain_test_id(value):
            raise ValueError("not a plain test id")
        return value


class _Added(_Change):
    failed_runs: Annotated[int, Field(ge=0, le=MAX_RUN_COUNT)]


class EncodedDecision(_Strict):
    version: Annotated[int, Field(ge=FORMAT_VERSION, le=FORMAT_VERSION)]
    base_sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    """The commit of main the decision was made for."""
    additions: tuple[_Added, ...] = Field(max_length=MAX_CHANGES)
    moves: tuple[_Change, ...] = Field(max_length=MAX_CHANGES)
    failing: tuple[_Change, ...] = Field(max_length=MAX_FAILING)

    @model_validator(mode="after")
    def _bounded_and_without_repeats(self) -> EncodedDecision:
        tests = [change.test for change in (*self.additions, *self.moves, *self.failing)]
        changes = len(self.additions) + len(self.moves)
        if not tests or changes > MAX_CHANGES or len(set(tests)) != len(tests):
            raise ValueError("no change, too many changes or a test twice")
        return self


def encode(decision: Decision, base_sha: str) -> str:
    """One line of JSON."""
    encoded = EncodedDecision(
        version=FORMAT_VERSION,
        base_sha=base_sha,
        additions=tuple(
            _Added(test=a.test, runs=a.runs, run_count=a.run_count, failed_runs=a.failed_runs)
            for a in decision.additions
        ),
        moves=tuple(
            _Change(test=m.test, runs=m.runs, run_count=m.run_count) for m in decision.moves
        ),
        failing=tuple(
            _Change(test=f.test, runs=f.runs, run_count=f.run_count) for f in decision.failing
        ),
    )
    return encoded.model_dump_json()


def parse(text: str) -> EncodedDecision:
    if len(text) > MAX_ENCODED_LENGTH:
        raise BotError("the decision is too large")
    try:
        return EncodedDecision.model_validate_json(text)
    except ValueError:  # pydantic's error quotes the input, so it is dropped
        raise BotError("the decision is not in the expected form") from None


def resolve(encoded: EncodedDecision, entries: Collection[QuarantineEntry]) -> Decision:
    """The decision against the checked-out file: a move names one of its flaky entries, and
    an addition a test that has none."""
    by_test = {entry.test: entry for entry in entries}
    moves = []
    for move in encoded.moves:
        entry = by_test.get(move.test)
        if entry is None or entry.state is not QuarantineState.FLAKY:
            raise BotError("the decision moves a test that has no flaky entry")
        moves.append(Move(move.test, move.runs, move.run_count, entry.links))
    if any(added.test in by_test for added in encoded.additions):
        raise BotError("the decision adds a test that has an entry")
    additions = tuple(
        Addition(a.test, a.runs, a.run_count, a.failed_runs) for a in encoded.additions
    )
    if any({f.test, f.test.partition("[")[0]} & by_test.keys() for f in encoded.failing):
        raise BotError("the decision reports a quarantined test as failing")
    failing = tuple(Failing(f.test, f.runs, f.run_count) for f in encoded.failing)
    return Decision(additions, tuple(moves), failing=failing)
