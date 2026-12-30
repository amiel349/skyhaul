"""The run's results: a summary of flaky tests and a machine-readable file.

A test that failed and then passed on a rerun is ``flaky``, never ``passed``.

Only the controlling process writes: with pytest-xdist, every worker's reports are forwarded
to it, so one writer sees the whole run and there is nothing to merge. The write is atomic.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

import pytest
from pydantic import BaseModel, ConfigDict

from tests.infra.policy.selection import QUARANTINE_PROPERTY, TEST_ID_PROPERTY, RunSet
from tests.infra.utils.json_files import write_json

SCHEMA_VERSION: Final = 1
MAX_ERROR_LENGTH: Final = 500
NOT_ENDED: Final = "the run stopped before the test ended"


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    FLAKY = "flaky"


class ResultEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test: str
    outcome: Outcome
    attempts: int
    quarantine: str | None
    first_error: str | None


class RunResults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    run_set: RunSet
    retries_enabled: bool
    exit_status: int
    finished_at: datetime
    summary: dict[Outcome, int]
    flaky: list[str]
    tests: list[ResultEntry]


@dataclass
class _Record:
    attempt: int = 0
    final: set[str] = field(default_factory=set)
    """The outcomes of the latest attempt's phases."""
    ended: bool = False
    """The latest attempt got to its teardown, so all of its phases reported."""
    rerun: bool = False
    quarantine: str | None = None
    first_error: str | None = None


class ResultsLedger:
    """Folds the reports of each test (3 phases per attempt) into one result."""

    def __init__(self, redact: Callable[[str], str]) -> None:
        self._redact = redact
        self._records: dict[str, _Record] = {}

    def add(self, report: pytest.TestReport) -> None:
        properties = dict(report.user_properties)
        # The id as quarantine.yaml writes it. A crashed worker's report has no properties.
        test_id = str(properties.get(TEST_ID_PROPERTY, report.nodeid))
        record = self._records.setdefault(test_id, _Record())
        # pytest-rerunfailures numbers the attempts from 0 in ``report.rerun``.
        attempt = int(getattr(report, "rerun", 0))
        if attempt > record.attempt:
            record.attempt, record.final, record.ended = attempt, set(), False
        outcome = str(report.outcome)
        record.final.add(outcome)
        record.ended = record.ended or report.when == "teardown"
        record.rerun = record.rerun or outcome == "rerun"
        if outcome in ("rerun", "failed") and record.first_error is None:
            record.first_error = self._redact(_error_line(report))[:MAX_ERROR_LENGTH]
        if QUARANTINE_PROPERTY in properties:
            record.quarantine = str(properties[QUARANTINE_PROPERTY])

    def results(self) -> list[ResultEntry]:
        return [
            ResultEntry(
                test=test,
                outcome=_outcome(record),
                attempts=record.attempt + 1,
                quarantine=record.quarantine,
                first_error=record.first_error or (None if record.ended else NOT_ENDED),
            )
            for test, record in sorted(self._records.items())
        ]


def _outcome(record: _Record) -> Outcome:
    # "rerun" in the last attempt: the run stopped before the next attempt reported.
    if record.final & {"failed", "rerun"}:
        return Outcome.FAILED
    if not record.ended:
        # The run was stopped inside the test (pytest.exit, Ctrl-C): only its setup passed.
        return Outcome.FAILED
    if "skipped" in record.final:
        return Outcome.SKIPPED
    return Outcome.FLAKY if record.rerun else Outcome.PASSED


def _error_line(report: pytest.TestReport) -> str:
    crash = getattr(report.longrepr, "reprcrash", None)
    if crash is not None:
        return f"{report.when}: {crash.message}"
    lines = report.longreprtext.strip().splitlines()
    return f"{report.when}: {lines[-1] if lines else 'no message'}"


class ResultsPlugin:
    def __init__(
        self,
        ledger: ResultsLedger,
        run_set: RunSet,
        *,
        retries: bool,
        path: Path | None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._ledger = ledger
        self._run_set = run_set
        self._retries = retries
        self._path = path
        self._now = now

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self._ledger.add(report)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        results = self._ledger.results()
        # Nothing quarantined as flaky is a good run of the flaky set, not an error.
        nothing_to_run = exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED and not results
        if self._run_set is RunSet.FLAKY and nothing_to_run:
            session.exitstatus = exitstatus = pytest.ExitCode.OK
        # The opposite for the main set: a run in which every test was skipped, for example
        # all of them quarantined, proved nothing and must not pass.
        all_skipped = bool(results) and all(r.outcome is Outcome.SKIPPED for r in results)
        if self._run_set is RunSet.MAIN and exitstatus == pytest.ExitCode.OK and all_skipped:
            session.exitstatus = exitstatus = pytest.ExitCode.NO_TESTS_COLLECTED
        if self._path is None:
            return
        document = RunResults(
            schema_version=SCHEMA_VERSION,
            run_set=self._run_set,
            retries_enabled=self._retries,
            exit_status=int(exitstatus),
            finished_at=self._now(),
            summary={o: sum(r.outcome is o for r in results) for o in Outcome},
            flaky=[r.test for r in results if r.outcome is Outcome.FLAKY],
            tests=results,
        )
        write_json(self._path, document.model_dump(mode="json"))

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        flaky = [r for r in self._ledger.results() if r.outcome is Outcome.FLAKY]
        if flaky:
            terminalreporter.section("flaky: passed only after a rerun")
            for result in flaky:
                terminalreporter.line(f"FLAKY {result.test} ({result.attempts} attempts)")
                terminalreporter.line(f"      first failure in {result.first_error}")
