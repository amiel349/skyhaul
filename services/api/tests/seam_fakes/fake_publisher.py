"""A publisher for ``create_app(publisher=)`` that never touches a broker."""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import Future
from typing import Any

from skyhaul_api.commands.publisher import Outcome


class ScriptedPublisher:
    """Answers each ``submit`` with the next scripted ``Outcome`` and records it in ``sent``
    as ``(command type, msg_id)``. Stands in for ``CommandPublisher``: no thread, no broker."""

    deadline_s = 1.0
    connected = True

    def __init__(self, outcomes: Iterable[Outcome]) -> None:
        self._outcomes = iter(outcomes)
        self.sent: list[tuple[str, str]] = []

    def submit(self, message: Any, body: bytes) -> Future[Outcome]:
        self.sent.append((message.type.value, message.msg_id))
        outcome = next(self._outcomes, None)
        if outcome is None:
            raise AssertionError(f"unscripted publish: {message.type.value}")
        future: Future[Outcome] = Future()
        future.set_result(outcome)
        return future

    def stop(self) -> None:
        """Nothing runs, so nothing stops (``make_app`` stops every publisher it was given)."""
