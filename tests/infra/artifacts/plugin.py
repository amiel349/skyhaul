"""Redacts every pytest report and attaches the framework log to a failed test, with the
service log lines of that test."""

from __future__ import annotations

from collections.abc import Callable, Generator
from datetime import UTC, datetime
from typing import Any, Final

import allure
import pytest

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.outcome import FAILED
from tests.infra.artifacts.publishing import TestArtifacts
from tests.infra.artifacts.redaction import Redactor
from tests.infra.artifacts.service_logs import ARTIFACT_NAME, ServiceLogCollector

LOG_NAME: Final = "framework log"
STARTED: Final = pytest.StashKey[datetime]()
SERVICE_LOGS_TAKEN: Final = pytest.StashKey[bool]()


class ArtifactsPlugin:
    def __init__(
        self,
        redactor: Redactor,
        log: FrameworkLog,
        service_logs: ServiceLogCollector | None = None,
        artifacts_of: Callable[[pytest.Item], TestArtifacts] | None = None,
    ) -> None:
        """``service_logs`` is None when there is nowhere to read them from. ``artifacts_of``
        gives the artifacts of an item's running attempt."""
        self.redactor = redactor
        self.log = log
        self._service_logs = service_logs
        self._artifacts_of = artifacts_of

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        # Every attempt of every test starts with an empty log, and not failed.
        self.log.clear()
        item.stash[FAILED] = False
        item.stash[SERVICE_LOGS_TAKEN] = False
        item.stash[STARTED] = datetime.now(UTC)

    # trylast makes this the innermost wrapper: the report is clean before Allure and the
    # terminal read it.
    @pytest.hookimpl(hookwrapper=True, trylast=True)
    def pytest_runtest_makereport(self, item: pytest.Item) -> Generator[None, Any, None]:
        outcome = yield
        report: pytest.TestReport = outcome.get_result()
        if report.failed:
            item.stash[FAILED] = True
        self._redact(report)
        if report.failed and (text := self.log.text()):
            report.sections.append((f"{LOG_NAME} ({report.when})", text))
            allure.attach(text, name=LOG_NAME, attachment_type=allure.attachment_type.TEXT)
        if report.failed:
            self._add_service_logs(item)

    def _add_service_logs(self, item: pytest.Item) -> None:
        """Once per attempt, at its first failure. Nothing that goes wrong here may change
        what the test's result is."""
        if self._service_logs is None or self._artifacts_of is None:
            return
        if item.stash.get(SERVICE_LOGS_TAKEN, False):
            return
        item.stash[SERVICE_LOGS_TAKEN] = True
        try:
            artifacts = self._artifacts_of(item)
            try:
                self._service_logs.collect(artifacts, self.log.correlation_ids, item.stash[STARTED])
            # pytest.fail.Exception: a test timeout that fires while the logs are read.
            except (Exception, pytest.fail.Exception) as exc:
                # The type only: the message could quote what has not been checked.
                artifacts.withhold(ARTIFACT_NAME, f"not collected: {type(exc).__name__}")
        except (Exception, pytest.fail.Exception) as exc:
            item.warn(pytest.PytestWarning(f"{ARTIFACT_NAME} not attached: {type(exc).__name__}"))

    def _redact(self, report: pytest.TestReport) -> None:
        redact = self.redactor.redact
        report.sections = [(title, redact(content)) for title, content in report.sections]
        if isinstance(report.longrepr, tuple):  # a skip: (path, line, reason)
            path, line, reason = report.longrepr
            report.longrepr = (path, line, redact(reason))
        elif report.longrepr is not None:
            # Replaced only when something was removed, so clean tracebacks keep their format.
            original = report.longreprtext
            if (clean := redact(original)) != original:
                report.longrepr = clean
