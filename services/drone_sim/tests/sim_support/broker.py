"""RabbitMQ for the simulator's integration and API-layer tests: the image the stack runs, with
fresh credentials per run and the management API. One container for the session."""

from __future__ import annotations

import base64
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pika
from testcontainers.community.rabbitmq import RabbitMqContainer

# Same tag as deploy/compose.yaml, so tests run against the broker the stack uses.
RABBITMQ_IMAGE = "rabbitmq:3.13-management-alpine"
MANAGEMENT_PORT = 15672


@dataclass
class Broker:
    container: RabbitMqContainer
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    management_url: str = ""
    auth: str = field(default="", repr=False)

    @property
    def params(self) -> pika.ConnectionParameters:
        return pika.ConnectionParameters(
            host=self.host,
            port=self.port,
            credentials=pika.PlainCredentials(self.user, self.password),
        )

    def api(self, method: str, path: str) -> Any:
        """Call the management API. Retries while the plugin is still starting."""
        request = urllib.request.Request(  # noqa: S310 - local container URL
            f"{self.management_url}/api/{path}",
            method=method,
            headers={"Authorization": self.auth, "X-Reason": "integration test"},
        )
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                    raw = response.read()
                    return json.loads(raw) if raw else None
            except (urllib.error.URLError, ConnectionError):
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def queue(self, name: str) -> dict[str, Any]:
        result: dict[str, Any] = self.api("GET", f"queues/%2F/{urllib.parse.quote(name)}")
        return result

    def rabbitmqctl(self, *args: str) -> None:
        code, output = self.container.exec(["rabbitmqctl", *args])
        assert code == 0, output

    def dead_letters(self) -> list[bytes]:
        """Drain `fleet.dead` and return the bodies (each test looks for its own)."""
        connection = pika.BlockingConnection(self.params)
        channel = connection.channel()
        bodies: list[bytes] = []
        while True:
            method, _, body = channel.basic_get("fleet.dead", auto_ack=True)
            if method is None:
                break
            bodies.append(body)
        connection.close()
        return bodies


@contextmanager
def rabbitmq() -> Iterator[Broker]:
    # Fresh credentials per run: no well-known test password.
    user, password = "skyhaul-test", secrets.token_urlsafe(24)
    container = RabbitMqContainer(RABBITMQ_IMAGE, username=user, password=password)
    container.with_exposed_ports(MANAGEMENT_PORT)
    with container:
        host = container.get_container_host_ip()
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        yield Broker(
            container=container,
            host=host,
            port=int(container.get_exposed_port(5672)),
            user=user,
            password=password,
            management_url=f"http://{host}:{container.get_exposed_port(MANAGEMENT_PORT)}",
            auth=f"Basic {token}",
        )
