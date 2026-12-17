"""API settings, from environment variables only. Secrets have no defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from skyhaul_fleet_core.settings import SettingsError, optional_int, require, require_secret

MAX_BODY_BYTES = 64 * 1024


# Cloudflare Turnstile's token check (issue #314).
SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


@dataclass(frozen=True)
class Config:
    # The URLs carry passwords, so they stay out of repr() and tracebacks.
    database_url: str = field(repr=False)
    redis_url: str = field(repr=False)
    jwt_secret: str = field(repr=False)
    rabbitmq_host: str
    rabbitmq_user: str
    rabbitmq_password: str = field(repr=False)
    rabbitmq_port: int = 5672
    rabbitmq_vhost: str = "/"
    # How often the Socket.IO sweep disconnects expired or disabled sessions (ADR 0014).
    socket_sweep_s: int = 30
    # Session refresh (ADR 0018): absolute family lifetime, reuse grace, cookie Secure flag.
    refresh_token_ttl_s: int = 604800
    refresh_grace_s: int = 10
    auth_cookie_secure: bool = True
    # Visitor sessions and sandboxes of the public demo (ADR 0019). Off unless
    # SANDBOX_ENABLED=true; only then are the simulator control API settings read.
    sandbox_enabled: bool = False
    visitor_session_ttl_s: int = 7200
    sandbox_max_drones_total: int = 40
    sandbox_idle_s: int = 600
    sandbox_daily_per_ip: int = 10
    sim_control_url: str = ""
    # Held only by the sandbox manager's control client; never logged.
    sim_control_token: str = field(default="", repr=False)
    # Auth rate limits, requests per minute (ADR 0011, 0018). Today's values; only the E2E
    # stack raises them (ADR 0021), because its workers share one address.
    login_limit_per_ip_email: int = 5
    login_limit_per_ip: int = 20
    session_limit_per_ip: int = 30
    # Visitor sessions per address, per minute and per day (ADR 0019). Raised like the above.
    visitor_limit_per_ip: int = 5
    visitor_daily_limit_per_ip: int = 30
    # Feedback per address per day (issue 230). Raised like the above.
    feedback_daily_limit_per_ip: int = 10
    # The trusted edge of the public demo (ADR 0027): with TRUSTED_EDGE=cloudflare, the client
    # address comes from nginx's X-Skyhaul-Client-IP, but only with nginx's EDGE_TOKEN beside it.
    trusted_edge: bool = False
    edge_token: str = field(default="", repr=False)
    # The human check before a visitor's sandbox starts (issue #314): both keys or neither.
    turnstile_site_key: str = ""
    turnstile_secret_key: str = field(default="", repr=False)
    # Not environment settings: tests point it at a fake siteverify, or shorten them.
    turnstile_verify_url: str = SITEVERIFY_URL
    sandbox_reaper_s: float = 30.0
    sandbox_heartbeat_timeout_s: float = 15.0


def load_config() -> Config:
    """Read the settings. Raises ``SettingsError`` naming the first bad variable."""
    return Config(
        database_url=require("DATABASE_URL"),
        redis_url=require("REDIS_URL"),
        jwt_secret=require_secret("JWT_SECRET", min_length=32),
        rabbitmq_host=require("RABBITMQ_HOST"),
        rabbitmq_user=require("RABBITMQ_USER"),
        rabbitmq_password=require("RABBITMQ_PASSWORD"),
        rabbitmq_port=optional_int("RABBITMQ_PORT", 5672),
        rabbitmq_vhost=os.environ.get("RABBITMQ_VHOST", "") or "/",
        socket_sweep_s=optional_int("SOCKET_SWEEP_S", 30),
        refresh_token_ttl_s=optional_int("REFRESH_TOKEN_TTL_S", 604800),
        refresh_grace_s=optional_int("REFRESH_GRACE_S", 10),
        auth_cookie_secure=optional_bool("AUTH_COOKIE_SECURE", default=True),
        visitor_session_ttl_s=optional_int("VISITOR_SESSION_TTL_S", 7200),
        login_limit_per_ip_email=_limit("LOGIN_LIMIT_PER_IP_EMAIL", 5),
        login_limit_per_ip=_limit("LOGIN_LIMIT_PER_IP", 20),
        session_limit_per_ip=_limit("SESSION_LIMIT_PER_IP", 30),
        visitor_limit_per_ip=_limit("VISITOR_LIMIT_PER_IP", 5),
        visitor_daily_limit_per_ip=_limit("VISITOR_DAILY_LIMIT_PER_IP", 30),
        feedback_daily_limit_per_ip=_limit("FEEDBACK_DAILY_LIMIT_PER_IP", 10),
        **_sandbox_settings(),
        **_edge_settings(),
    )


def _limit(name: str, default: int) -> int:
    """A request limit: a positive integer."""
    value = optional_int(name, default)
    if value < 1:
        raise SettingsError(f"{name} must be at least 1")
    return value


def _edge_settings() -> dict[str, Any]:
    """``TRUSTED_EDGE``: empty (the socket peer is the client) or ``cloudflare``, which needs
    ``EDGE_TOKEN``, the secret nginx sends with the headers it vouches for."""
    edge = os.environ.get("TRUSTED_EDGE", "").strip().lower()
    if not edge:
        return {"trusted_edge": False}
    if edge != "cloudflare":
        raise SettingsError("TRUSTED_EDGE must be empty or cloudflare")
    return {"trusted_edge": True, "edge_token": require_secret("EDGE_TOKEN", min_length=32)}


def _turnstile_settings() -> dict[str, Any]:
    """Both Turnstile keys or neither (issue #314). The secret is checked like other secrets."""
    site_key = os.environ.get("TURNSTILE_SITE_KEY", "").strip()
    has_secret = bool(os.environ.get("TURNSTILE_SECRET_KEY", "").strip())
    if not site_key and not has_secret:
        return {}
    if not site_key or not has_secret:
        raise SettingsError("TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY go together")
    return {
        "turnstile_site_key": site_key,
        "turnstile_secret_key": require_secret("TURNSTILE_SECRET_KEY", min_length=20),
    }


def _sandbox_settings() -> dict[str, Any]:
    """With sandboxes off nothing else is read, so no simulator setting is needed."""
    if not optional_bool("SANDBOX_ENABLED", default=False):
        return {"sandbox_enabled": False}
    return {
        "sandbox_enabled": True,
        **_turnstile_settings(),
        "sandbox_max_drones_total": optional_int("SANDBOX_MAX_DRONES_TOTAL", 40),
        "sandbox_idle_s": optional_int("SANDBOX_IDLE_S", 600),
        "sandbox_daily_per_ip": optional_int("SANDBOX_DAILY_PER_IP", 10),
        "sim_control_url": _http_url("SIM_CONTROL_URL"),
        "sim_control_token": require_secret("SIM_CONTROL_TOKEN", min_length=32),
    }


def _http_url(name: str) -> str:
    """An http(s) URL with a host, without credentials, query or fragment."""
    value = require(name).strip().rstrip("/")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise SettingsError(f"{name} must be an http(s) URL without credentials or query")
    return value


def optional_bool(name: str, *, default: bool) -> bool:
    """``true`` or ``false`` (any case); empty means ``default``."""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw not in ("true", "false"):
        raise SettingsError(f"{name} must be true or false")
    return raw == "true"
