"""Copilot service entry point."""

import os
import re
from uuid import UUID, uuid4

import httpx
import redis
from flask import Flask, Response, g, jsonify, request
from redis.backoff import NoBackoff
from redis.retry import Retry

from skyhaul_copilot.access import ChatError, sandbox_owner, unauthorized, unavailable
from skyhaul_copilot.gemini import GeminiConfig, GeminiProvider


def create_app(*, transport: httpx.BaseTransport | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    if gemini := GeminiConfig.from_env():
        app.extensions["skyhaul.gemini"] = GeminiProvider(gemini)
    fleet_url = os.environ["FLEET_API_URL"]
    password = os.environ["COPILOT_REDIS_PASSWORD"]
    if not password:
        raise ValueError("COPILOT_REDIS_PASSWORD is required")
    cache = redis.Redis(
        host=os.environ["REDIS_HOST"],
        username="copilot",
        password=password,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )

    @app.errorhandler(ChatError)
    def chat_error(error: ChatError) -> tuple[Response, int]:
        return jsonify(code=error.code, message=str(error), request_id=str(uuid4())), error.status

    def check_redis() -> None:
        try:
            cache.ping()
        except redis.RedisError:
            raise unavailable() from None

    @app.get("/readyz")
    def ready() -> Response:
        check_redis()
        return jsonify(status="ok")

    @app.before_request
    def check_access() -> None:
        if request.endpoint is None or request.endpoint == "ready":
            return
        auth = request.authorization
        if (
            auth is None
            or auth.type.lower() != "bearer"
            or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", auth.token or "")
        ):
            raise unauthorized()
        # Each request owns its credentials and cookie jar. Only the fixed fleet
        # origin receives the token, including when an upstream sends a redirect.
        with httpx.Client(
            base_url=fleet_url,
            headers={"Authorization": f"Bearer {auth.token}"},
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=3,
        ) as client:
            g.owner = sandbox_owner(client)
        check_redis()

    # Parsing and confirmation land in PRs 4 and 5. Until then both routes fail closed.
    @app.post("/api/v1/copilot/messages")
    def messages() -> Response:
        raise unavailable()

    @app.post("/api/v1/copilot/proposals/<uuid:id>/confirm")
    def confirm(id: UUID) -> Response:
        raise unavailable()

    return app
