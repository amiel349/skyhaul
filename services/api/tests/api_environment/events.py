from __future__ import annotations

import json
from collections.abc import Mapping

import redis
from skyhaul_fleet_core.keys import EVENTS_CHANNEL

from tests.client.actor import Actor
from tests.client.client import VisitorSession
from tests.client.events.listener import EventListener, new_socket_client, refusal
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

EVENT_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 10.0


class Events:
    """The live events the API pushes over its sockets."""

    def __init__(self, url: str, redis_url: str, log: FrameworkLog, redactor: Redactor) -> None:
        self._url = url
        self._redis_url = redis_url
        self._log = log
        self._redactor = redactor
        self._listeners: list[EventListener] = []

    def listen(
        self, who: Actor | VisitorSession, *drone_ids: str, every_sandbox: bool = False
    ) -> EventListener:
        """A Socket.IO listener, already in its rooms, that hears what ``who`` is sent about
        ``drone_ids`` (and their namespaces; with ``every_sandbox``, of any sandbox). Open it
        before the action. It is closed after the test, which fails if it lost an event."""
        listener = EventListener(
            new_socket_client(),
            self._url,
            who.token,
            drone_ids,
            log=self._log,
            redact=self._redactor.redact,
            timeout=EVENT_TIMEOUT_S,
            connect_timeout=CONNECT_TIMEOUT_S,
            every_sandbox=every_sandbox,
        )
        listener.connect()
        self._listeners.append(listener)
        return listener

    def refusal(self, auth: Mapping[str, str] | None, query: str = "") -> str:
        """The reason the server gives for refusing a socket that connects with ``auth``, and
        ``query`` after the URL (``?token=...``, which the server must ignore)."""
        return refusal(
            new_socket_client(),
            self._url + query,
            auth,
            connect_timeout=CONNECT_TIMEOUT_S,
            redact=self._redactor.redact,
        )

    def publish(self, event: str, data: Mapping[str, object]) -> None:
        """Publish ``event`` on the Redis channel the API fans out to its sockets, as the
        ingestor and the sandbox manager do: no ingestor runs in this layer."""
        client = redis.Redis.from_url(self._redis_url)
        try:
            client.publish(EVENTS_CHANNEL, json.dumps({"event": event, "data": dict(data)}))
        finally:
            client.close()

    def close(self) -> None:
        listeners, self._listeners = self._listeners, []
        failures: list[Exception] = []
        for listener in listeners:
            try:
                listener.close()
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup("live events were lost", failures)
