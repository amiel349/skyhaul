"""Redacts every pytest report and attaches the framework log to a failed test."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any, Final

import allure
import pytest

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.outcome import FAILED
from tests.infra.artifacts.redaction import Redactor

LOG_NAME: Final = "framework log"


class ArtifactsPlugin:
    def __init__(self, redactor: Redactor, log: FrameworkLog) -> None:
        self.redactor = redactor
        self.log = log

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        # Every attempt of every test starts with an empty log, and not failed.
        self.log.clear()
        item.stash[FAILED] = False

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
