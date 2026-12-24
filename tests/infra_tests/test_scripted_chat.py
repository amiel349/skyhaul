"""The fake Gemini's control surface: discarding an unused reply, reply sequences, hangs and
the record of requests."""

import json
import time
from http import HTTPStatus
from secrets import token_urlsafe
from typing import Any

import pytest
from flask.testing import FlaskClient

from tools.fake_llm.server import create_app

PROMPT = "Synthetic chat request"


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> tuple[FlaskClient, dict[str, str]]:
    token = token_urlsafe(32)
    monkeypatch.setenv("FAKE_LLM_CONTROL_TOKEN", token)
    client = create_app().test_client()
    headers = {"Authorization": f"Bearer {token}"}
    registration = {"message": PROMPT, "status": HTTPStatus.OK, "body": {"status": "completed"}}
    response = client.post("/control/replies", headers=headers, json=registration)
    assert response.status_code == HTTPStatus.CREATED
    return client, headers


def test_discard_clears_an_unused_reply(registered: tuple[FlaskClient, dict[str, str]]) -> None:
    client, headers = registered
    response = client.delete("/control/replies", headers=headers, json={"message": PROMPT})
    assert response.status_code == HTTPStatus.NO_CONTENT

    reply = client.post(
        "/v1beta/interactions",
        headers={"x-goog-api-key": "e2e-fake-llm"},
        # Copilot's Interactions input: the current message is the last user_input step.
        json={
            "input": [
                {
                    "type": "user_input",
                    "content": [{"type": "text", "text": json.dumps({"message": PROMPT})}],
                }
            ]
        },
    )

    assert reply.status_code == HTTPStatus.BAD_REQUEST
    assert reply.json == {"error": "unscripted_message"}


def test_discard_requires_the_control_token(
    registered: tuple[FlaskClient, dict[str, str]],
) -> None:
    client, _ = registered

    reply = client.delete("/control/replies", json={"message": PROMPT})

    assert reply.status_code == HTTPStatus.UNAUTHORIZED


def _ask(client: FlaskClient, message: str) -> Any:
    text = json.dumps({"message": message})
    steps = [{"type": "user_input", "content": [{"type": "text", "text": text}]}]
    return client.post(
        "/v1beta/interactions", headers={"x-goog-api-key": "e2e-fake-llm"}, json={"input": steps}
    )


def test_a_reply_sequence_is_used_in_order_so_a_retry_gets_the_next_reply() -> None:
    token = token_urlsafe(32)
    client = create_app(token).test_client()
    headers = {"Authorization": f"Bearer {token}"}
    replies = [
        {"status": HTTPStatus.SERVICE_UNAVAILABLE, "body": {}},
        {"status": HTTPStatus.OK, "body": {"status": "completed"}},
    ]
    registration = {"message": PROMPT, "replies": replies}
    response = client.post("/control/replies", headers=headers, json=registration)
    assert response.status_code == HTTPStatus.CREATED

    answers = [_ask(client, PROMPT) for _ in range(3)]

    assert [a.status_code for a in answers] == [
        HTTPStatus.SERVICE_UNAVAILABLE,
        HTTPStatus.OK,
        HTTPStatus.BAD_REQUEST,
    ]
    assert answers[2].json == {"error": "unscripted_message"}


def test_a_hang_waits_then_answers_503() -> None:
    token = token_urlsafe(32)
    client = create_app(token).test_client()
    headers = {"Authorization": f"Bearer {token}"}
    registration = {"message": PROMPT, "replies": [{"hang_s": 0.2}]}
    response = client.post("/control/replies", headers=headers, json=registration)
    assert response.status_code == HTTPStatus.CREATED

    started = time.monotonic()
    answer = _ask(client, PROMPT)

    assert answer.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert time.monotonic() - started >= 0.2


@pytest.mark.parametrize(
    "registration",
    [
        pytest.param({"message": PROMPT, "replies": []}, id="no reply"),
        pytest.param({"message": PROMPT, "replies": [{"hang_s": 31}]}, id="hang too long"),
        pytest.param(
            {"message": PROMPT, "replies": [{"status": HTTPStatus.FOUND, "body": {}}]}, id="status"
        ),
        pytest.param(
            {
                "message": PROMPT,
                "replies": [{"status": HTTPStatus.OK, "body": {}}],
                "status": HTTPStatus.OK,
            },
            id="both shapes",
        ),
    ],
)
def test_an_invalid_sequence_is_refused(registration: dict[str, object]) -> None:
    token = token_urlsafe(32)
    client = create_app(token).test_client()

    answer = client.post(
        "/control/replies", headers={"Authorization": f"Bearer {token}"}, json=registration
    )

    assert answer.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_every_request_is_recorded_under_its_message_for_the_control_token() -> None:
    token = token_urlsafe(32)
    client = create_app(token).test_client()
    headers = {"Authorization": f"Bearer {token}"}
    _ask(client, PROMPT)  # unscripted: refused, and still recorded

    record = client.get("/control/requests", headers=headers, query_string={"message": PROMPT})

    assert record.status_code == HTTPStatus.OK
    assert record.json is not None
    (call,) = record.json["requests"]
    assert json.loads(call["input"][-1]["content"][0]["text"]) == {"message": PROMPT}
    response = client.get("/control/requests", query_string={"message": PROMPT})
    assert response.status_code == HTTPStatus.UNAUTHORIZED


def test_a_reset_forgets_every_script_and_record_for_the_control_token() -> None:
    token = token_urlsafe(32)
    client = create_app(token).test_client()
    headers = {"Authorization": f"Bearer {token}"}
    body = {"status": "completed", "steps": []}
    client.post(
        "/control/replies",
        headers=headers,
        json={"message": "a", "status": HTTPStatus.OK, "body": body},
    )
    _ask(client, PROMPT)

    assert client.delete("/control/all").status_code == HTTPStatus.UNAUTHORIZED
    assert client.delete("/control/all", headers=headers).status_code == HTTPStatus.NO_CONTENT

    record = client.get("/control/requests", headers=headers, query_string={"message": PROMPT})
    assert record.json == {"requests": []}
    assert _ask(client, "a").status_code == HTTPStatus.BAD_REQUEST
