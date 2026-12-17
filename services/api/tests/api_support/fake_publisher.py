"""Publishers for ``create_app(publisher=)``: a scripted one that never touches a broker, and a
real one that counts what it is asked to send."""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import Future
from typing import Any

from skyhaul_api.commands.publisher import CommandPublisher, Outcome, broker_connect
from skyhaul_api.config import Config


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


class CountingPublisher(CommandPublisher):
    """The real publisher, which also lists the ``msg_id`` of every command it was given."""

    def __init__(self, config: Config) -> None:
        super().__init__(
            broker_connect(
                config.rabbitmq_host,
                config.rabbitmq_port,
                config.rabbitmq_vhost,
                config.rabbitmq_user,
                config.rabbitmq_password,
            )
        )
        self.submitted: list[str] = []

    def submit(self, message: Any, body: bytes) -> Future[Outcome]:
        self.submitted.append(message.msg_id)
        return super().submit(message, body)
