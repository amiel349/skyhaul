"""Copilot service entry point."""

import json
import logging
import re
from time import monotonic
from uuid import UUID, uuid4

import httpx
import redis
from flask import Flask, Response, g, jsonify, request
from redis.backoff import NoBackoff
from redis.retry import Retry
from werkzeug.exceptions import RequestEntityTooLarge

from skyhaul_copilot.access import ChatError, sandbox_owner, unauthorized, unavailable
from skyhaul_copilot.budgets import ChatBudgets
from skyhaul_copilot.config import CopilotConfig
from skyhaul_copilot.gemini import GeminiProvider
from skyhaul_copilot.memory import Conversations
from skyhaul_copilot.messages import Message, reply_to_message
from skyhaul_copilot.places import demo_area
from skyhaul_copilot.proposals import Proposals
from skyhaul_copilot.wire import unique_members

log = logging.getLogger(__name__)


def create_app(
    config: CopilotConfig | None = None, *, transport: httpx.BaseTransport | None = None
) -> Flask:
    """The copilot. Without ``config`` it reads the environment (``CopilotConfig.from_env``).
    ``transport`` replaces the fleet API client's transport, for unit tests."""
    settings = config if config is not None else CopilotConfig.from_env()
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
    app.logger.setLevel(logging.INFO)
    provider = GeminiProvider(settings.gemini) if settings.gemini else None
    message_config = settings.messages
    edge = settings.edge
    demo_area()  # A missing demo area file fails the start, not the first map click.
    fleet_url = settings.fleet_url
    cache = redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        username="copilot",
        password=settings.redis_password,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )

    budgets = ChatBudgets(
        cache, gemini_limits=message_config.gemini_limits, visitor_limits=settings.visitor_limits
    )
    proposals = Proposals(cache)
    conversations = Conversations(cache)

    @app.errorhandler(ChatError)
    def chat_error(error: ChatError) -> tuple[Response, int]:
        request_id = getattr(g, "request_id", None) or str(uuid4())
        if request.endpoint in ("messages", "confirm", "conversation"):
            log.info(
                "chat request_id=%s provider=none duration_ms=%d code=%s",
                request_id,
                (monotonic() - g.chat_started) * 1000,
                error.code,
            )
        response = jsonify(code=error.code, message=str(error), request_id=request_id)
        if error.retry_after is not None:
            response.headers["Retry-After"] = str(error.retry_after)
        return response, error.status

    @app.errorhandler(RequestEntityTooLarge)
    def oversized_message(_: RequestEntityTooLarge) -> tuple[Response, int]:
        return chat_error(
            ChatError(422, "invalid_message", "Enter a message of 1 to 500 characters.")
        )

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
        g.chat_started = monotonic()
        auth = request.authorization
        if (
            auth is None
            or auth.type.lower() != "bearer"
            or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", auth.token or "")
        ):
            raise unauthorized()
        g.request_id = str(uuid4())
        # Keep one caller-scoped client for the gate and snapshot. Redirects are refused.
        g.fleet = httpx.Client(
            base_url=fleet_url,
            headers={"Authorization": f"Bearer {auth.token}"},
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=3,
        )
        g.owner = sandbox_owner(g.fleet)

    @app.teardown_request
    def close_fleet(_: BaseException | None) -> None:
        if client := g.pop("fleet", None):
            client.close()

    @app.post("/api/v1/copilot/messages")
    def messages() -> Response:
        try:
            data = (
                json.loads(request.get_data(), object_pairs_hook=unique_members)
                if request.is_json
                else None
            )
        except (ValueError, RecursionError):
            data = None
        message = Message.from_json(data)
        result = reply_to_message(
            message,
            fleet=g.fleet,
            owner=g.owner,
            budgets=budgets,
            proposals=proposals,
            conversations=conversations,
            config=message_config,
            gemini=provider,
            request_id=g.request_id,
            country=edge.country(request.headers),
        )
        log.info(
            "chat request_id=%s provider=%s duration_ms=%d code=%s",
            g.request_id,
            result.provider,
            (monotonic() - g.chat_started) * 1000,
            result.code,
        )
        return jsonify(result.body())

    @app.post("/api/v1/copilot/proposals/<uuid:id>/confirm")
    def confirm(id: UUID) -> Response:
        result = proposals.confirm(g.fleet, g.owner, id)
        log.info(
            "chat request_id=%s provider=none duration_ms=%d code=%s",
            g.request_id,
            (monotonic() - g.chat_started) * 1000,
            "partial_failure" if "failed" in result else "accepted",
        )
        return jsonify(result)

    @app.delete("/api/v1/copilot/conversation")
    def conversation() -> Response:
        # New chat. The owner and namespace come from the checks in check_access.
        conversations.clear(g.owner)
        log.info(
            "chat request_id=%s provider=none duration_ms=%d code=conversation_cleared",
            g.request_id,
            (monotonic() - g.chat_started) * 1000,
        )
        return Response(status=204)

    return app
