"""``skyhaul.events``: opens a test's event listeners and closes them with the test."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from tests.client.events.listener import EventListener, SocketClient, new_socket_client
from tests.client.framework_log import FrameworkLog
from tests.client.transport import TokenSource
from tests.infra.timeouts import Timeouts


class Subscriber(Protocol):
    """An actor, as far as the live events care: whose token the socket presents."""

    @property
    def token(self) -> TokenSource: ...


class Identified(Protocol):
    @property
    def id(self) -> str: ...


class Events:
    def __init__(
        self,
        url: str,
        *,
        log: FrameworkLog,
        redact: Callable[[str], str],
        timeouts: Timeouts,
        new_client: Callable[[], SocketClient] = new_socket_client,
    ) -> None:
        self._url = url
        self._log = log
        self._redact = redact
        self._timeouts = timeouts
        self._new_client = new_client
        self._open: list[EventListener] = []

    def listen(
        self, actor: Subscriber, *drones: Identified, every_sandbox: bool = False
    ) -> EventListener:
        """A listener, already connected, that hears what ``actor`` is sent about
        ``drones`` (with ``every_sandbox``, about any visitor's drone as well). Open it before
        the action whose events you wait for."""
        listener = EventListener(
            self._new_client(),
            self._url,
            actor.token,
            [drone.id for drone in drones],
            log=self._log,
            redact=self._redact,
            timeout=self._timeouts.event,
            connect_timeout=self._timeouts.http,
            every_sandbox=every_sandbox,
        )
        listener.connect()
        self._open.append(listener)
        return listener

    def close(self) -> None:
        """Close every listener. All are tried; the failures are raised together."""
        listeners, self._open = self._open, []
        failures: list[Exception] = []
        for listener in listeners:
            try:
                listener.close()
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup("live events were lost", failures)
