"""JSON log lines on stderr. ``extra=`` fields (correlation_id, drone_id, ...) become
top-level keys. Callers never pass message bodies, credentials or URLs."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, Final

from skyhaul_fleet_core.commands import COMMAND_UPDATED

_STANDARD: Final = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        doc: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        doc.update({k: v for k, v in vars(record).items() if k not in _STANDARD})
        doc.setdefault("correlation_id", None)
        if record.exc_info:
            doc["exc"] = self.formatException(record.exc_info)
        return json.dumps(doc, default=str)


def log_command_updates(log: logging.Logger, events: list[dict[str, Any]]) -> None:
    """One line per command that changed, under the command's own correlation id, so that
    the request that sent it can be followed here. Call it only once the change is
    committed. Never the payload or the drone's NACK text."""
    for event in events:
        if event["event"] != COMMAND_UPDATED:
            continue
        command = event["data"]
        log.info(
            "command updated",
            extra={
                "correlation_id": command["correlation_id"],
                "command_msg_id": command["id"],
                "drone_id": command["drone_id"],
                "status": command["status"],
            },
        )


def configure(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    logging.getLogger("pika").setLevel(logging.WARNING)
