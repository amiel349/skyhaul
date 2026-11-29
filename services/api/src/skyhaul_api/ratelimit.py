"""Rate limits with Flask-Limiter on Redis. Login (ADR 0011): 5/min per (ip, email) and
20/min per ip. Refresh and logout: 30/min per ip each. Commands: 30/min per user. Alert
removal (ADR 0020): bulk 20/min per user (dry runs included), single 300/min per user.
Visitor sessions (ADR 0019): 5/min and 30/day per ip; the daily cap answers
``visitor_daily_limit``. With Redis down the limiter fails closed: the limited endpoint
answers 503.

Every per-ip key comes from ``skyhaul_api.client_ip``. Keys carry a hash of the email, never
the email itself.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Final

from flask import Flask, Response, current_app, request
from flask_limiter import Limiter, RateLimitExceeded, RequestLimit
from limits.errors import StorageError
from redis import RedisError

from skyhaul_api.audit.service import record_now
from skyhaul_api.auth.guard import principal
from skyhaul_api.client_ip import client_ip
from skyhaul_api.errors import error_response

log = logging.getLogger(__name__)

LOGIN_ENDPOINT: Final = "auth.login"
LOGIN_PER_IP_EMAIL: Final = "5/minute"
LOGIN_PER_IP: Final = "20/minute"
# Session refresh and logout (ADR 0018): a tab refreshes every ~14 minutes.
SESSION_ENDPOINTS: Final = ("auth.refresh_session", "auth.logout")
SESSION_PER_IP: Final = "30/minute"
COMMAND_ENDPOINT: Final = "commands.send_command"
# Mission writes that publish commands draw from the same per-user counter as commands.
MISSION_COMMAND_ENDPOINTS: Final = (
    "missions.create_mission",
    "missions.start_mission",
    "missions.abort_mission",
)
COMMANDS_PER_USER: Final = "30/minute"
COMMAND_SCOPE: Final = "commands"
# Alert removal (ADR 0020). Separate endpoints, separate counters.
ALERT_REMOVE_LIMITS: Final = {
    "alerts.remove_alerts": "20/minute",
    "alerts.remove_alert": "300/minute",
}
# Visitor sessions (ADR 0019). Not counted while sandboxes are off, so the route stays a 404.
VISITOR_ENDPOINT: Final = "auth.start_visitor_session"
VISITOR_PER_IP: Final = "5/minute"
VISITOR_PER_IP_DAILY: Final = "30/day"
STORAGE_TIMEOUT_S: Final = 2


def ip_key() -> str:
    return client_ip() or "unknown"


def client_ip_and_email() -> str:
    body = request.get_json(silent=True)
    email = body.get("email") if isinstance(body, dict) else None
    digest = hashlib.sha256(str(email).strip().lower().encode()).hexdigest()[:32]
    return f"{ip_key()}|{digest}"


def user_key() -> str:
    """The signed-in user; the guard has authenticated the request before any view runs."""
    return f"user:{principal().user.id}"


def _audit_breach(_limit: RequestLimit) -> None:
    record_now(action="auth.login", outcome="denied", actor=None, data={"reason": "rate_limited"})


def _sandbox_off() -> bool:
    return not current_app.extensions["skyhaul.config"].sandbox_enabled


def _visitor_daily_limit(_limit: RequestLimit) -> Response:
    return error_response(
        429, "visitor_daily_limit", "Too many visitor sessions from this address today."
    )


def init_rate_limits(app: Flask, redis_url: str) -> Limiter:
    limiter = Limiter(
        ip_key,
        app=app,
        storage_uri=redis_url,
        storage_options={
            "socket_timeout": STORAGE_TIMEOUT_S,
            "socket_connect_timeout": STORAGE_TIMEOUT_S,
        },
        headers_enabled=True,
        swallow_errors=False,
        in_memory_fallback_enabled=False,
        key_prefix="skyhaul:ratelimit",
    )
    # The limiter checks a decorated view in its wrapper, so the wrapper replaces the view.
    login: Any = app.view_functions[LOGIN_ENDPOINT]
    login = limiter.limit(LOGIN_PER_IP, key_func=ip_key, on_breach=_audit_breach)(login)
    login = limiter.limit(
        LOGIN_PER_IP_EMAIL, key_func=client_ip_and_email, on_breach=_audit_breach
    )(login)
    app.view_functions[LOGIN_ENDPOINT] = login
    for endpoint in SESSION_ENDPOINTS:
        view: Any = app.view_functions[endpoint]
        app.view_functions[endpoint] = limiter.limit(SESSION_PER_IP, key_func=ip_key)(view)
    visitor: Any = app.view_functions[VISITOR_ENDPOINT]
    visitor = limiter.limit(VISITOR_PER_IP, key_func=ip_key, exempt_when=_sandbox_off)(visitor)
    visitor = limiter.limit(
        VISITOR_PER_IP_DAILY,
        key_func=ip_key,
        exempt_when=_sandbox_off,
        on_breach=_visitor_daily_limit,
    )(visitor)
    app.view_functions[VISITOR_ENDPOINT] = visitor
    # One shared scope: a command and a mission launch spend from a single counter.
    commands = limiter.shared_limit(COMMANDS_PER_USER, scope=COMMAND_SCOPE, key_func=user_key)
    for endpoint in (COMMAND_ENDPOINT, *MISSION_COMMAND_ENDPOINTS):
        view = app.view_functions[endpoint]
        app.view_functions[endpoint] = commands(view)
    for endpoint, limit in ALERT_REMOVE_LIMITS.items():
        view = app.view_functions[endpoint]
        app.view_functions[endpoint] = limiter.limit(limit, key_func=user_key)(view)
    app.register_error_handler(RateLimitExceeded, _limited)
    app.register_error_handler(StorageError, _storage_down)
    app.register_error_handler(RedisError, _storage_down)
    return limiter


def _limited(exc: RateLimitExceeded) -> Response:
    """The body an ``on_breach`` callback chose (a daily cap), else the usual ``rate_limited``.
    Flask-Limiter adds ``Retry-After`` to either."""
    if isinstance(exc.response, Response):
        return exc.response
    return error_response(429, "rate_limited", "Too many requests.")


def _storage_down(exc: Exception) -> Response:
    log.warning("rate limit storage unavailable (%s); refusing", type(exc).__name__)
    return error_response(503, "rate_limit_unavailable", "Rate limiting is unavailable.")
