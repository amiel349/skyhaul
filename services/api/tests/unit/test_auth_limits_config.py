"""The login, session, visitor and feedback limits come from settings; the defaults are
today's values."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

import pytest
from skyhaul_api import create_app
from skyhaul_api.commands.publisher import CommandPublisher
from skyhaul_api.config import Config, load_config
from skyhaul_api.realtime import stop_realtime
from skyhaul_fleet_core.settings import SettingsError

LIMIT_VARS = (
    "LOGIN_LIMIT_PER_IP_EMAIL",
    "LOGIN_LIMIT_PER_IP",
    "SESSION_LIMIT_PER_IP",
    "VISITOR_LIMIT_PER_IP",
    "VISITOR_DAILY_LIMIT_PER_IP",
    "FEEDBACK_DAILY_LIMIT_PER_IP",
)


class RecordingLimiter:
    """Stands in for Flask-Limiter: remembers each limit string, changes no view."""

    limits: list[str] = []  # noqa: RUF012

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        RecordingLimiter.limits = []

    def limit(self, limit: Any, **_kwargs: Any) -> Callable[[Any], Any]:
        if isinstance(limit, str):
            RecordingLimiter.limits.append(limit)
        return lambda view: view

    def shared_limit(self, *_args: Any, **_kwargs: Any) -> Callable[[Any], Any]:
        return lambda view: view


def _set_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://u@db/x",
        "REDIS_URL": "redis://redis:6379/0",
        "JWT_SECRET": secrets.token_hex(20),
        "RABBITMQ_HOST": "mq",
        "RABBITMQ_USER": "u",
        "RABBITMQ_PASSWORD": secrets.token_hex(8),
    }.items():
        monkeypatch.setenv(name, value)
    for name in LIMIT_VARS:
        monkeypatch.delenv(name, raising=False)


def test_unset_limits_are_todays_values_and_set_ones_are_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    config = load_config()
    assert (config.login_limit_per_ip_email, config.login_limit_per_ip) == (5, 20)
    assert config.session_limit_per_ip == 30
    assert (config.visitor_limit_per_ip, config.visitor_daily_limit_per_ip) == (5, 30)
    assert config.feedback_daily_limit_per_ip == 10

    monkeypatch.setenv("LOGIN_LIMIT_PER_IP_EMAIL", "50")
    monkeypatch.setenv("LOGIN_LIMIT_PER_IP", "500")
    monkeypatch.setenv("SESSION_LIMIT_PER_IP", "600")
    monkeypatch.setenv("VISITOR_LIMIT_PER_IP", "70")
    monkeypatch.setenv("VISITOR_DAILY_LIMIT_PER_IP", "800")
    monkeypatch.setenv("FEEDBACK_DAILY_LIMIT_PER_IP", "900")
    config = load_config()
    assert (config.login_limit_per_ip_email, config.login_limit_per_ip) == (50, 500)
    assert config.session_limit_per_ip == 600
    assert (config.visitor_limit_per_ip, config.visitor_daily_limit_per_ip) == (70, 800)
    assert config.feedback_daily_limit_per_ip == 900


def test_a_limit_below_one_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("LOGIN_LIMIT_PER_IP", "0")
    with pytest.raises(SettingsError, match="LOGIN_LIMIT_PER_IP"):
        load_config()


def test_the_limiter_gets_the_configured_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("skyhaul_api.ratelimit.Limiter", RecordingLimiter)
    config = Config(
        database_url="postgresql+psycopg://nobody@127.0.0.1:1/none",
        redis_url="redis://127.0.0.1:1/0",
        jwt_secret=secrets.token_hex(32),
        rabbitmq_host="127.0.0.1",
        rabbitmq_user="nobody",
        rabbitmq_password=secrets.token_hex(8),
        rabbitmq_port=1,
        login_limit_per_ip_email=51,
        login_limit_per_ip=52,
        session_limit_per_ip=53,
        visitor_limit_per_ip=54,
        visitor_daily_limit_per_ip=55,
        feedback_daily_limit_per_ip=56,
    )
    app = create_app(config, publisher=CommandPublisher(lambda: None))
    stop_realtime(app)
    expected = {"51/minute", "52/minute", "53/minute", "54/minute", "55/day", "56/day"}
    assert expected <= set(RecordingLimiter.limits)
