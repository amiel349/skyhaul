"""The E2E stack as a source of service logs. The one place where the test run meets how the
stack is operated; everything about Docker is in tools/e2e_stack.py."""

from __future__ import annotations

from datetime import datetime

from tools.e2e_stack import Stack


class E2EStackLogs:
    def __init__(self, stack: Stack, *, timeout: float) -> None:
        self._stack = stack
        self._timeout = timeout

    def secret_values(self) -> tuple[str, ...]:
        return self._stack.secret_values()

    def lines_since(self, since: datetime) -> str:
        return self._stack.service_logs(since.isoformat(timespec="seconds"), self._timeout)
