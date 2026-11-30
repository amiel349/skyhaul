"""Redaction at the point where Allure writes to disk.

Allure builds a failure message from the raw exception (not from the pytest report), and it
records parameters, steps and captured output. Its file logger is the one place all of that
passes through, so this module replaces it: nothing unredacted ever reaches ``allure-results``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import allure_commons
import attr
from allure_commons.logger import AllureFileLogger

from tests.infra.evidence.artifacts import ApprovedBinaries
from tests.infra.evidence.redaction import Redactor

WITHHELD = b"Attachment withheld: it is not text, and there is no scrubber for its type.\n"
"""Fail closed. A binary passes only if ``artifacts.py`` checked and approved those exact
bytes (a scrubbed trace, a screenshot, a video)."""


class RedactingFileLogger(AllureFileLogger):
    def __init__(self, report_dir: str, redactor: Redactor, approved: ApprovedBinaries) -> None:
        super().__init__(report_dir)
        self._redactor = redactor
        self._approved = approved

    @allure_commons.hookimpl
    def report_result(self, result: Any) -> None:
        super().report_result(self._scrubbed(result))

    @allure_commons.hookimpl
    def report_container(self, container: Any) -> None:
        super().report_container(self._scrubbed(container))

    @allure_commons.hookimpl
    def report_globals(self, globals_item: Any) -> None:
        super().report_globals(self._scrubbed(globals_item))

    @allure_commons.hookimpl
    def report_attached_data(self, body: str | bytes, file_name: str) -> None:
        super().report_attached_data(self._scrubbed_body(body), file_name)

    @allure_commons.hookimpl
    def report_attached_file(self, source: str, file_name: str) -> None:
        # Not copied as the parent would: the copy goes through the same redaction.
        super().report_attached_data(self._scrubbed_body(Path(source).read_bytes()), file_name)

    def _scrubbed_body(self, body: str | bytes) -> str | bytes:
        if isinstance(body, bytes):
            if body in self._approved:
                return body
            try:
                body = body.decode("utf-8")
            except UnicodeDecodeError:
                return WITHHELD
        return self._redactor.redact(body)

    def _scrubbed(self, value: Any) -> Any:
        """``value`` with every string redacted; Allure's attrs models are changed in place."""
        if isinstance(value, str):
            return self._redactor.redact(value)
        if isinstance(value, list):
            return [self._scrubbed(item) for item in value]
        if isinstance(value, dict):
            return {key: self._scrubbed(item) for key, item in value.items()}
        if attr.has(type(value)):
            for field in attr.fields(type(value)):
                setattr(value, field.name, self._scrubbed(getattr(value, field.name)))
        return value


def install_allure_redaction(
    report_dir: str, redactor: Redactor, approved: ApprovedBinaries
) -> Callable[[], None]:
    """Put the redacting writer in place of Allure's file logger, and return the function
    that puts the original back. Run it before Allure's own cleanup, which looks its writer
    up. Raises if there is nothing to replace, so an Allure upgrade cannot silently turn
    redaction off."""
    manager = allure_commons.plugin_manager
    writers = [p for p in manager.get_plugins() if type(p) is AllureFileLogger]
    if len(writers) != 1:
        raise RuntimeError(
            f"expected one Allure file logger, found {len(writers)}; evidence would not be redacted"
        )
    original = writers[0]
    name = manager.get_name(original)
    replacement = RedactingFileLogger(report_dir, redactor, approved)
    manager.unregister(original)
    manager.register(replacement, name=name)

    def restore() -> None:
        manager.unregister(replacement)
        manager.register(original, name=name)

    return restore
