"""The fake Gemini control surface can discard a registered, unused reply."""

import json
from secrets import token_urlsafe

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
    registration = {"message": PROMPT, "status": 200, "body": {"status": "completed"}}
    assert client.post("/control/replies", headers=headers, json=registration).status_code == 201
    return client, headers


def test_discard_clears_an_unused_reply(registered: tuple[FlaskClient, dict[str, str]]) -> None:
    client, headers = registered
    assert (
        client.delete("/control/replies", headers=headers, json={"message": PROMPT}).status_code
        == 204
    )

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

    assert reply.status_code == 400
    assert reply.json == {"error": "unscripted_message"}


def test_discard_requires_the_control_token(
    registered: tuple[FlaskClient, dict[str, str]],
) -> None:
    client, _ = registered

    reply = client.delete("/control/replies", json={"message": PROMPT})

    assert reply.status_code == 401
