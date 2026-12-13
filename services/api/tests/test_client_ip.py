"""The client address behind the public demo's trusted edge (ADR 0027): the socket peer without
one; behind it, nginx's header, only with nginx's secret."""

from __future__ import annotations

import secrets

import pytest
from flask import Flask
from skyhaul_api.client_ip import CLIENT_IP_HEADER, EDGE_HEADER, client_ip, limit_key
from skyhaul_api.config import load_config
from skyhaul_fleet_core.settings import SettingsError

TOKEN = secrets.token_urlsafe(32)
PEER = "172.18.0.5"  # nginx, or any container that reaches the API directly


class _Edge:
    """The two settings ``client_ip`` reads, as ``Config`` holds them."""

    def __init__(self, *, trusted: bool) -> None:
        self.trusted_edge = trusted
        self.edge_token = TOKEN if trusted else ""


def _ip(*, trusted: bool, headers: dict[str, str]) -> str | None:
    app = Flask(__name__)
    app.extensions["skyhaul.config"] = _Edge(trusted=trusted)
    with app.test_request_context(headers=headers, environ_base={"REMOTE_ADDR": PEER}):
        return client_ip()


def test_without_a_trusted_edge_the_socket_peer_is_the_client_and_headers_are_ignored() -> None:
    forged = {CLIENT_IP_HEADER: "203.0.113.7", EDGE_HEADER: TOKEN, "X-Forwarded-For": "1.2.3.4"}

    assert _ip(trusted=False, headers=forged) == PEER


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ("203.0.113.7", "203.0.113.7"),
        (" 2001:db8::1 ", "2001:db8::1"),
        ("", None),
        ("not-an-address", None),
        ("203.0.113.7, 10.0.0.1", None),
    ],
)
def test_behind_the_edge_nginxs_header_is_the_client_when_it_is_an_address(
    sent: str, expected: str | None
) -> None:
    assert _ip(trusted=True, headers={CLIENT_IP_HEADER: sent, EDGE_HEADER: TOKEN}) == expected


@pytest.mark.parametrize("token", ["", "wrong", TOKEN[:-1]])
def test_behind_the_edge_a_request_without_nginxs_secret_has_no_client_address(
    token: str,
) -> None:
    """A container on the internal network, or anything that skipped nginx, is not believed;
    and it is not given the socket peer, which behind the edge would be nginx for everyone."""
    headers = {CLIENT_IP_HEADER: "203.0.113.7"} | ({EDGE_HEADER: token} if token else {})

    assert _ip(trusted=True, headers=headers) is None


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff:ffff:ffff:ffff", True),  # one /64: one client
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),  # two /64s: two clients
        ("::ffff:203.0.113.7", "203.0.113.7", True),  # IPv4-mapped is the IPv4 client
        ("203.0.113.7", "203.0.113.8", False),
    ],
)
def test_rate_limits_count_an_ipv6_client_by_its_64(first: str, second: str, same: bool) -> None:
    assert (limit_key(first) == limit_key(second)) is same


def _required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://u@db/x",
        "REDIS_URL": "redis://redis:6379/0",
        "JWT_SECRET": secrets.token_hex(20),
        "RABBITMQ_HOST": "mq",
        "RABBITMQ_USER": "u",
        "RABBITMQ_PASSWORD": secrets.token_hex(8),
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("TRUSTED_EDGE", "EDGE_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def test_the_edge_is_off_by_default_and_cloudflare_needs_a_long_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _required_env(monkeypatch)
    assert load_config().trusted_edge is False

    monkeypatch.setenv("TRUSTED_EDGE", "cloudflare")
    with pytest.raises(SettingsError, match="EDGE_TOKEN"):
        load_config()
    monkeypatch.setenv("EDGE_TOKEN", secrets.token_hex(8))
    with pytest.raises(SettingsError, match="EDGE_TOKEN"):
        load_config()

    monkeypatch.setenv("EDGE_TOKEN", TOKEN)
    config = load_config()
    assert (config.trusted_edge, config.edge_token) == (True, TOKEN)
    assert TOKEN not in repr(config)


def test_an_unknown_edge_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _required_env(monkeypatch)
    monkeypatch.setenv("TRUSTED_EDGE", "anything")

    with pytest.raises(SettingsError, match="TRUSTED_EDGE"):
        load_config()
