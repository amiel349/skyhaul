"""Scripted Interactions replies for the isolated E2E stack."""

import hmac
import json
import os
from threading import Lock
from typing import Any

from flask import Flask, Response, jsonify, request

MAX_SCRIPTS = 1024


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


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    control_token = os.environ["FAKE_LLM_CONTROL_TOKEN"].encode()
    if len(control_token) < 32:
        raise ValueError("FAKE_LLM_CONTROL_TOKEN must be at least 32 characters")
    lock = Lock()
    scripts: dict[str, tuple[int, dict[str, Any]]] = {}

    @app.get("/healthz")
    def health() -> Response:
        return jsonify(status="ok")

    def authorized() -> bool:
        presented = request.headers.get("Authorization", "").encode()
        return hmac.compare_digest(presented, b"Bearer " + control_token)

    @app.post("/control/replies")
    def register() -> tuple[Response, int]:
        if not authorized():
            return jsonify(error="unauthorized"), 401
        script = request.get_json(silent=True)
        if not isinstance(script, dict):
            return jsonify(error="invalid_script"), 422
        message, status, body = script.get("message"), script.get("status"), script.get("body")
        if (
            not isinstance(message, str)
            or not 1 <= len(message) <= 500
            or type(status) is not int
            or status not in {200, 400, 429, 500, 503}
            or not isinstance(body, dict)
        ):
            return jsonify(error="invalid_script"), 422
        with lock:
            if message in scripts:
                return jsonify(error="duplicate_message"), 409
            if len(scripts) >= MAX_SCRIPTS:
                return jsonify(error="script_capacity"), 503
            scripts[message] = (status, body)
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
        return Response(status=204)

    @app.post("/v1beta/interactions")
    def interact() -> tuple[Response, int]:
        if request.headers.get("x-goog-api-key") != "e2e-fake-llm":
            return jsonify(error="unauthorized"), 401
        body = request.get_json(silent=True)
        prompt = latest_prompt(body.get("input") if isinstance(body, dict) else None)
        if prompt is None:
            return jsonify(error="invalid_input"), 400
        with lock:
            reply = scripts.pop(prompt["message"], None)
        if reply is None:
            return jsonify(error="unscripted_message"), 400
        status, payload = reply
        return jsonify(payload), status

    return app
