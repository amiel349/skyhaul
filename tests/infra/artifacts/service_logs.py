"""The service log lines that belong to one failed test.

The API and the ingestor log one JSON object per line. Of a raw log this keeps only the lines
whose ``correlation_id`` or ``request_id`` is one the test used, and of those lines only the
fields in ``ALLOWED_FIELDS``. Everything else is dropped: other tests' lines, lines that are
not JSON, fields nobody has reviewed, and values that are not plain text, numbers or flags.

What is kept is redacted, then read by the leak check, which shares no code with the redactor.
If it finds anything, the whole log is withheld.

Where the lines come from is a ``ServiceLogSource``: this module knows nothing about how the
services run.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from typing import Final, Protocol

from tests.infra.artifacts.leak_check import LeakCheck
from tests.infra.artifacts.publishing import TestArtifacts
from tests.infra.artifacts.redaction import Redactor

ID_FIELDS: Final = ("correlation_id", "request_id")
ALLOWED_FIELDS: Final = (
    # Every line.
    "ts",
    "level",
    "logger",
    "msg",
    "exc",
    *ID_FIELDS,
    # The API (services/api, logs.EXTRA_FIELDS).
    "namespace",
    "method",
    "path",
    "status",
    "duration_ms",
    # The ingestor and the command publisher.
    "msg_id",
    "command_msg_id",
    "mission_id",
    "drone_id",
    "queue",
    "reason",
    "event",
    "raised",
    "deleted",
    "moved",
    "missions_failed",
)
CLOCK_MARGIN: Final = timedelta(seconds=60)
"""Read from a little before the test: the clock that stamps the logs (Docker's machine) may
differ from this one's. The ids, not the time, decide what is kept."""

ARTIFACT_NAME: Final = "service logs"


class ServiceLogSource(Protocol):
    def secret_values(self) -> tuple[str, ...]:
        """The secrets the services run with, which their logs must never show."""
        ...

    def lines_since(self, since: datetime) -> str:
        """The services' raw log lines. Unchecked: nothing but ``filtered_lines`` reads it."""
        ...


def filtered_lines(raw: str, ids: Collection[str], redact: Callable[[str], str]) -> list[str]:
    """The lines of ``raw`` that carry one of ``ids``, as JSON with only the allowed fields,
    redacted, oldest first."""
    wanted = frozenset(ids)
    kept: list[tuple[str, str]] = []
    for line in raw.splitlines():
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict):
            continue
        if not any(isinstance(entry.get(f), str) and entry[f] in wanted for f in ID_FIELDS):
            continue
        clean = {
            name: redact(value) if isinstance(value, str) else value
            for name in ALLOWED_FIELDS
            if name in entry
            and isinstance(value := entry[name], str | int | float | bool | type(None))
        }
        kept.append((str(clean.get("ts", "")), json.dumps(clean)))
    return [line for _, line in sorted(kept, key=lambda item: item[0])]


class ServiceLogCollector:
    def __init__(self, source: ServiceLogSource, redactor: Redactor) -> None:
        self._source = source
        self._redactor = redactor
        self._leak_check = LeakCheck(redactor)

    def collect(self, artifacts: TestArtifacts, ids: Collection[str], started: datetime) -> None:
        """Add the lines of the test that began at ``started`` to ``artifacts``, or a note
        that says why there are none."""
        if not ids:
            artifacts.text(ARTIFACT_NAME, "No request or message of this test has an id.\n")
            return
        # Registered first, so that the redactor and the leak check know every one of them.
        self._redactor.register(*self._source.secret_values())
        raw = self._source.lines_since(started - CLOCK_MARGIN)
        lines = filtered_lines(raw, ids, self._redactor.redact)
        content = self._redactor.redact(
            "\n".join(lines) + "\n" if lines else "No service log line has an id of this test.\n"
        )
        if problem := self._leak_check.problem_in(content.encode()):
            artifacts.withhold(ARTIFACT_NAME, f"the filtered lines still hold {problem}")
        else:
            artifacts.text(ARTIFACT_NAME, content)
