"""Rate limits with Flask-Limiter on Redis. Login (ADR 0011): 5/min per (ip, email) and
20/min per ip. Refresh and logout: 30/min per ip each. Commands: 30/min per user (per
sandbox for a visitor). Alert removal (ADR 0020): bulk 20/min per user (dry runs included),
single 300/min per user. Visitor sessions (ADR 0019): 5/min and 30/day per ip; the daily cap
answers ``visitor_daily_limit``. Sandboxes (ADR 0019): 5 starts/hour per user and
``SANDBOX_DAILY_PER_IP``/day per ip (``sandbox_daily_limit``), refused human checks 10/min
per ip (issue #314), mission writes 20/min and fault actions 6/min per sandbox. An admin's own
sandbox (#111) has the same start caps and fault limit; their commands and mission writes
keep the staff counters (per user) on every drone, theirs included. With Redis down the
limiter fails closed: the limited endpoint answers 503.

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
from skyhaul_fleet_core.keys import sandbox_limit_key
from skyhaul_fleet_core.models import Role

from skyhaul_api.audit.service import record_now
from skyhaul_api.auth.guard import principal
from skyhaul_api.client_ip import client_network
from skyhaul_api.config import Config
from skyhaul_api.errors import error_response
from skyhaul_api.tenancy import is_staff

log = logging.getLogger(__name__)

LOGIN_ENDPOINT: Final = "auth.login"
# These three are the defaults of Config (LOGIN_LIMIT_PER_IP_EMAIL, LOGIN_LIMIT_PER_IP,
# SESSION_LIMIT_PER_IP, a count per minute); only the E2E stack raises them (ADR 0021).
# Session refresh and logout (ADR 0018): a tab refreshes every ~14 minutes.
SESSION_ENDPOINTS: Final = ("auth.refresh_session", "auth.logout")
COMMAND_ENDPOINT: Final = "commands.send_command"
FLY_TO_ENDPOINT: Final = "commands.fly_to"
"""Sends ARM, TAKEOFF and GOTO (#273): three commands of the shared limit."""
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
# The counts are Config's (VISITOR_LIMIT_PER_IP, VISITOR_DAILY_LIMIT_PER_IP): 5 and 30.
# Sandboxes (ADR 0019): New simulation 5/hour per user and SANDBOX_DAILY_PER_IP per ip and
# day, counting only starts that were accepted; a sandbox's mission writes 20/min. Its
# command counter (30/min) is the one above, keyed by the namespace. Keys of a sandbox carry
# ``rl:sbx:<namespace>:`` so its stop finds and deletes them.
SANDBOX_START_ENDPOINT: Final = "sandbox.start_sandbox"
SANDBOX_STARTS_PER_USER: Final = "5/hour"
# Refused human checks (issue #314) per ip: each one costs a call to Cloudflare, and a refused
# start uses up no allowance above, so without this a bot could make the API call Cloudflare
# without end. Visitor sessions are cheap, so it is per address, not per user.
HUMAN_CHECKS_REFUSED_PER_IP: Final = "10/minute"
MISSION_WRITE_ENDPOINTS: Final = (
    *MISSION_COMMAND_ENDPOINTS,
    "missions.cancel_mission",
    # Rename and removal (ADR 0023): each writes an event or an audit row.
    "missions.update_mission",
    "missions.remove_mission",
)
SANDBOX_MISSION_WRITES: Final = "20/minute"
MISSION_WRITE_SCOPE: Final = "missions"
# Fault actions (ADR 0019): 6/min per sandbox, every attempt counted.
SANDBOX_FAULT_ENDPOINT: Final = "sandbox.inject_sandbox_fault"
SANDBOX_FAULTS: Final = "6/minute"
STORAGE_TIMEOUT_S: Final = 2
FEEDBACK_ENDPOINT: Final = "feedback.send_feedback"
FEEDBACK_PER_USER: Final = "3/hour"


def ip_key() -> str:
    """Per-address limits count IPv6 clients by their /64 (``client_network``)."""
    return client_network() or "unknown"


def client_ip_and_email() -> str:
    body = request.get_json(silent=True)
    email = body.get("email") if isinstance(body, dict) else None
    digest = hashlib.sha256(str(email).strip().lower().encode()).hexdigest()[:32]
    return f"{ip_key()}|{digest}"


def user_key() -> str:
    """The signed-in user; the guard has authenticated the request before any view runs."""
    return f"user:{principal().user.id}"


def _sandbox_namespace() -> str | None:
    """The visitor's scope, else None: staff, an admin with a sandbox included, keep their
    per-user command counter and no mission-write limit (the staff limits)."""
    caller = principal()
    return None if is_staff(caller.role) else caller.namespace


def command_key() -> str:
    """Commands are counted per sandbox for a visitor (ADR 0019: keyed by namespace, so
    visitors behind one NAT do not starve each other), per user for staff."""
    namespace = _sandbox_namespace()
    return user_key() if namespace is None else sandbox_limit_key(namespace, "commands")


def mission_write_key() -> str:
    namespace = _sandbox_namespace()
    return user_key() if namespace is None else sandbox_limit_key(namespace, "missions")


def fault_key() -> str:
    """Per sandbox, the visitor's or the admin's own (#111), so its stop deletes the counter;
    a caller without one is counted per user (and then gets a 404)."""
    namespace = principal().namespace
    return user_key() if namespace is None else sandbox_limit_key(namespace, "faults")


def _not_in_sandbox() -> bool:
    return _sandbox_namespace() is None


def _accepted(response: Response) -> bool:
    """Only a sandbox that was started (202) uses up the hourly and daily allowance."""
    return response.status_code == 202


def _check_refused(response: Response) -> bool:
    """A start the human check refused (403 challenge_failed, 503 challenge_unavailable)."""
    if response.status_code not in (403, 503):
        return False
    body = response.get_json(silent=True)
    return isinstance(body, dict) and str(body.get("error", "")).startswith("challenge_")


def _created(response: Response) -> bool:
    """Only stored feedback (201) uses up the feedback allowance."""
    return response.status_code == 201


def _sandbox_daily_limit(_limit: RequestLimit) -> Response:
    return error_response(429, "sandbox_daily_limit", "Too many sandboxes from this address today.")


def _sandbox_daily() -> str:
    return f"{current_app.extensions['skyhaul.config'].sandbox_daily_per_ip}/day"


def _audit_breach(_limit: RequestLimit) -> None:
    record_now(action="auth.login", outcome="denied", actor=None, data={"reason": "rate_limited"})


def _sandbox_off() -> bool:
    return not current_app.extensions["skyhaul.config"].sandbox_enabled


def _sandbox_off_or_admin() -> bool:
    """The owner's admin account starts sandboxes without the hourly and daily allowance
    (owner decision 2026-12-15). The capacity cap and one live sandbox per user still apply."""
    return _sandbox_off() or principal().role is Role.ADMIN


def _visitor_daily_limit(_limit: RequestLimit) -> Response:
    return error_response(
        429, "visitor_daily_limit", "Too many visitor sessions from this address today."
    )


def init_rate_limits(app: Flask, config: Config) -> Limiter:
    login_per_ip = f"{config.login_limit_per_ip}/minute"
    login_per_ip_email = f"{config.login_limit_per_ip_email}/minute"
    session_per_ip = f"{config.session_limit_per_ip}/minute"
    visitor_per_ip = f"{config.visitor_limit_per_ip}/minute"
    visitor_per_ip_daily = f"{config.visitor_daily_limit_per_ip}/day"
    limiter = Limiter(
        ip_key,
        app=app,
        storage_uri=config.redis_url,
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
    login = limiter.limit(login_per_ip, key_func=ip_key, on_breach=_audit_breach)(login)
    login = limiter.limit(
        login_per_ip_email, key_func=client_ip_and_email, on_breach=_audit_breach
    )(login)
    app.view_functions[LOGIN_ENDPOINT] = login
    for endpoint in SESSION_ENDPOINTS:
        view: Any = app.view_functions[endpoint]
        app.view_functions[endpoint] = limiter.limit(session_per_ip, key_func=ip_key)(view)
    visitor: Any = app.view_functions[VISITOR_ENDPOINT]
    visitor = limiter.limit(visitor_per_ip, key_func=ip_key, exempt_when=_sandbox_off)(visitor)
    visitor = limiter.limit(
        visitor_per_ip_daily,
        key_func=ip_key,
        exempt_when=_sandbox_off,
        on_breach=_visitor_daily_limit,
    )(visitor)
    app.view_functions[VISITOR_ENDPOINT] = visitor
    # One shared scope: a command and a mission launch spend from a single counter.
    commands = limiter.shared_limit(COMMANDS_PER_USER, scope=COMMAND_SCOPE, key_func=command_key)
    for endpoint in (COMMAND_ENDPOINT, *MISSION_COMMAND_ENDPOINTS):
        view = app.view_functions[endpoint]
        app.view_functions[endpoint] = commands(view)
    fly_to: Any = app.view_functions[FLY_TO_ENDPOINT]
    app.view_functions[FLY_TO_ENDPOINT] = limiter.shared_limit(
        COMMANDS_PER_USER, scope=COMMAND_SCOPE, key_func=command_key, cost=3
    )(fly_to)
    # A sandbox's mission writes on top (ADR 0019); staff are not counted here.
    mission_writes = limiter.shared_limit(
        SANDBOX_MISSION_WRITES,
        scope=MISSION_WRITE_SCOPE,
        key_func=mission_write_key,
        exempt_when=_not_in_sandbox,
    )
    for endpoint in MISSION_WRITE_ENDPOINTS:
        view = app.view_functions[endpoint]
        app.view_functions[endpoint] = mission_writes(view)
    start: Any = app.view_functions[SANDBOX_START_ENDPOINT]
    start = limiter.limit(
        SANDBOX_STARTS_PER_USER,
        key_func=user_key,
        exempt_when=_sandbox_off_or_admin,
        deduct_when=_accepted,
    )(start)
    start = limiter.limit(
        _sandbox_daily,
        key_func=ip_key,
        exempt_when=_sandbox_off_or_admin,
        deduct_when=_accepted,
        on_breach=_sandbox_daily_limit,
    )(start)
    start = limiter.limit(
        HUMAN_CHECKS_REFUSED_PER_IP,
        key_func=ip_key,
        exempt_when=_sandbox_off_or_admin,
        deduct_when=_check_refused,
    )(start)
    app.view_functions[SANDBOX_START_ENDPOINT] = start
    fault: Any = app.view_functions[SANDBOX_FAULT_ENDPOINT]
    fault = limiter.limit(SANDBOX_FAULTS, key_func=fault_key, exempt_when=_sandbox_off)(fault)
    app.view_functions[SANDBOX_FAULT_ENDPOINT] = fault
    for endpoint, limit in ALERT_REMOVE_LIMITS.items():
        view = app.view_functions[endpoint]
        app.view_functions[endpoint] = limiter.limit(limit, key_func=user_key)(view)
    feedback: Any = app.view_functions[FEEDBACK_ENDPOINT]
    feedback = limiter.limit(FEEDBACK_PER_USER, key_func=user_key, deduct_when=_created)(feedback)
    feedback_per_ip = f"{config.feedback_daily_limit_per_ip}/day"  # FEEDBACK_DAILY_LIMIT_PER_IP
    feedback = limiter.limit(feedback_per_ip, key_func=ip_key, deduct_when=_created)(feedback)
    app.view_functions[FEEDBACK_ENDPOINT] = feedback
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
