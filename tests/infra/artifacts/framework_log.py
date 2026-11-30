"""The per-test framework log: one JSON line per thing the framework did.

Callers pass named, harmless fields only (method, path, status, duration, correlation id).
Headers, cookies and bodies are never passed in. Every line is also redacted, as a backstop.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

from tests.infra.artifacts.redaction import Redactor


def _utc_now() -> datetime:
    return datetime.now(UTC)


class FrameworkLog:
    def __init__(self, redactor: Redactor, now: Callable[[], datetime] = _utc_now) -> None:
        self._redactor = redactor
        self._now = now
        self._lines: list[str] = []

    def record(self, event: str, **fields: object) -> None:
        entry = {"ts": self._now().isoformat(timespec="milliseconds"), "event": event, **fields}
        self._lines.append(self._redactor.redact(json.dumps(entry, default=str)))

    def clear(self) -> None:
        self._lines.clear()

    def text(self) -> str:
        # Redacted again: a secret may have been registered after a line was written.
        return self._redactor.redact("\n".join(self._lines))
