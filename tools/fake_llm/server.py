"""Scripted Interactions replies for the isolated E2E stack and copilot's API-layer tests.

A message gets one reply, or a sequence used in order (a retry after a 500 gets the next one).
A reply can be a hang: the fake waits, then answers 503, so the caller's timeout fires first.
Every request is recorded under its message, and the control API reads the record back."""

import hmac
import json
import os
import time
from threading import Lock
from typing import Any

from flask import Flask, Response, jsonify, request

MAX_SCRIPTS = 1024
MAX_REPLIES = 4
MAX_RECORDED = 16
MAX_HANG_S = 30
STATUSES = frozenset({200, 400, 429, 500, 503})


def latest_prompt(steps: object) -> dict[str, Any] | None:
    """The JSON of the last user_input step: Copilot sends earlier turns as steps before it."""
    if not isinstance(steps, list) or not steps or not isinstance(last := steps[-1], dict):
        return None
    content = last.get("content")
    if last.get("type") != "user_input" or not isinstance(content, list) or not content:
        return None
    part = content[0]
    if not isinstance(part, dict) or not isinstance(text := part.get("text"), str):
        return None
    try:
        prompt = json.loads(text)
    except ValueError:
        return None
    if not isinstance(prompt, dict) or not isinstance(prompt.get("message"), str):
        return None
    return prompt


def _reply(item: object) -> tuple[int, dict[str, Any]] | float | None:
    """A scripted reply: (status, body), the seconds of a hang, or None when it is invalid."""
    if not isinstance(item, dict):
        return None
    if "hang_s" in item:
        seconds = item["hang_s"]
        valid = type(seconds) in (int, float) and 0 < seconds <= MAX_HANG_S and len(item) == 1
        return float(seconds) if valid else None
    status, body = item.get("status"), item.get("body")
    if type(status) is not int or status not in STATUSES or not isinstance(body, dict):
        return None
    return status, body


def create_app(control_token: str | None = None) -> Flask:
    """``control_token`` defaults to ``FAKE_LLM_CONTROL_TOKEN``."""
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    token = control_token if control_token is not None else os.environ["FAKE_LLM_CONTROL_TOKEN"]
    control = token.encode()
    if len(control) < 32:
        raise ValueError("FAKE_LLM_CONTROL_TOKEN must be at least 32 characters")
    lock = Lock()
    scripts: dict[str, list[tuple[int, dict[str, Any]] | float]] = {}
    recorded: dict[str, list[object]] = {}

    @app.get("/healthz")
    def health() -> Response:
        return jsonify(status="ok")

    def authorized() -> bool:
        presented = request.headers.get("Authorization", "").encode()
        return hmac.compare_digest(presented, b"Bearer " + control)

    @app.post("/control/replies")
    def register() -> tuple[Response, int]:
        if not authorized():
            return jsonify(error="unauthorized"), 401
        script = request.get_json(silent=True)
        if not isinstance(script, dict):
            return jsonify(error="invalid_script"), 422
        message = script.get("message")
        items = script.get("replies", [script])
        replies = [_reply(item) for item in items] if isinstance(items, list) else []
        if (
            not isinstance(message, str)
            or not 1 <= len(message) <= 500
            or not 1 <= len(replies) <= MAX_REPLIES
            or any(reply is None for reply in replies)
            or ("replies" in script and ({"status", "body"} & script.keys()))
        ):
            return jsonify(error="invalid_script"), 422
        with lock:
            if message in scripts:
                return jsonify(error="duplicate_message"), 409
            if len(scripts) >= MAX_SCRIPTS:
                return jsonify(error="script_capacity"), 503
            scripts[message] = [reply for reply in replies if reply is not None]
        return jsonify(status="registered"), 201

    @app.delete("/control/replies")
    def discard() -> tuple[Response, int] | Response:
        if not authorized():
            return jsonify(error="unauthorized"), 401
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(message := body.get("message"), str):
            return jsonify(error="invalid_script"), 422
        with lock:
            scripts.pop(message, None)
            recorded.pop(message, None)
        return Response(status=204)

    @app.delete("/control/all")
    def reset() -> tuple[Response, int] | Response:
        """Forget every script and record: one test's leftovers cannot reach the next."""
        if not authorized():
            return jsonify(error="unauthorized"), 401
        with lock:
            scripts.clear()
            recorded.clear()
        return Response(status=204)

    @app.get("/control/requests")
    def received() -> tuple[Response, int] | Response:
        """The input steps of each request for ``message``, oldest first."""
        if not authorized():
            return jsonify(error="unauthorized"), 401
        message = request.args.get("message", "")
        with lock:
            inputs = list(recorded.get(message, []))
        return jsonify(requests=[{"input": steps} for steps in inputs])

    @app.post("/v1beta/interactions")
    def interact() -> tuple[Response, int]:
        if request.headers.get("x-goog-api-key") != "e2e-fake-llm":
            return jsonify(error="unauthorized"), 401
        body = request.get_json(silent=True)
        steps = body.get("input") if isinstance(body, dict) else None
        prompt = latest_prompt(steps)
        if prompt is None:
            return jsonify(error="invalid_input"), 400
        message = prompt["message"]
        with lock:
            if message in recorded or len(recorded) < MAX_SCRIPTS:
                calls = recorded.setdefault(message, [])
                if len(calls) < MAX_RECORDED:
                    calls.append(steps)
            queue = scripts.get(message)
            reply = queue.pop(0) if queue else None
            if queue is not None and not queue:
                del scripts[message]
        if reply is None:
            return jsonify(error="unscripted_message"), 400
        if isinstance(reply, float):
            time.sleep(reply)
            return jsonify(error="hung"), 503
        status, payload = reply
        return jsonify(payload), status

    return app
