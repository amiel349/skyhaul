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
        self._correlation_ids: set[str] = set()

    @property
    def correlation_ids(self) -> frozenset[str]:
        """Every correlation id recorded since the last ``clear``: the ids under which the
        services logged what this test did."""
        return frozenset(self._correlation_ids)

    def record(self, event: str, **fields: object) -> None:
        if correlation_id := fields.get("correlation_id"):
            self._correlation_ids.add(str(correlation_id))
        entry = {"ts": self._now().isoformat(timespec="milliseconds"), "event": event, **fields}
        self._lines.append(self._redactor.redact(json.dumps(entry, default=str)))

    def redact(self, value: str) -> str:
        return self._redactor.redact(value)

    def clear(self) -> None:
        self._lines.clear()
        self._correlation_ids.clear()

    def text(self) -> str:
        # Redacted again: a secret may have been registered after a line was written.
        return self._redactor.redact("\n".join(self._lines))
