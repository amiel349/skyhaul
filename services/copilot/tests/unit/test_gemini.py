"""Provider contract against the scripted Interactions server, with no network."""

import json
import secrets
import socket
import time
from collections.abc import Iterator
from dataclasses import dataclass
from http import HTTPStatus
from threading import Event
from typing import Any

import httpx
import pytest
from flask.testing import FlaskClient
from skyhaul_copilot.gemini import GeminiConfig, GeminiProvider, ProviderError, input_steps
from skyhaul_copilot.memory import Turn

from tools.fake_llm.server import create_app as create_fake

MESSAGE = "Land drone 2."
LAND = {"type": "land", "drone_id": "sbaaaaaaaaaa-d002"}
OUTPUT = {"schema_version": 2, "actions": [LAND]}


@dataclass
class Harness:
    client: FlaskClient
    control: dict[str, str]
    provider: GeminiProvider
    requests: list[httpx.Request]

    def register(self, body: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        result = self.client.post(
            "/control/replies",
            headers=self.control,
            json={"message": MESSAGE, "body": body, "status": status},
        )
        assert result.status_code == HTTPStatus.CREATED


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("FAKE_LLM_CONTROL_TOKEN", token)
    fake = create_fake().test_client()
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        reply = fake.post(request.url.path, headers=dict(request.headers), data=request.content)
        return httpx.Response(reply.status_code, content=reply.data, headers=dict(reply.headers))

    provider = GeminiProvider(
        GeminiConfig("e2e-fake-llm", "http://fake-llm:8200/v1beta/interactions"),
        transport=httpx.MockTransport(respond),
    )
    yield Harness(fake, {"Authorization": f"Bearer {token}"}, provider, requests)
    provider.close()


def output_body(value: object) -> dict[str, Any]:
    return {
        "status": "completed",
        "steps": [
            {"type": "model_output", "content": [{"type": "text", "text": json.dumps(value)}]}
        ],
    }


def test_provider_decodes_the_fake_interactions_response(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))

    assert harness.provider.parse(MESSAGE, {}) == OUTPUT


def test_provider_uses_an_equivalent_schema_for_gemini(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))

    harness.provider.parse(MESSAGE, {})

    (request,) = harness.requests
    schema = json.loads(request.content)["response_format"]["schema"]
    variants = schema["properties"]["actions"]["items"]["anyOf"]
    assert [variant["properties"]["type"]["enum"] for variant in variants] == [
        ["fly_to"],
        ["return_home"],
        ["land"],
        ["plan_mission"],
        ["takeoff"],
        ["set_speed"],
        ["start_mission"],
        ["abort_mission"],
        ["answer"],
        ["clarify"],
    ]


def test_provider_caps_the_models_answer_at_1024_tokens(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))

    harness.provider.parse(MESSAGE, {})

    (request,) = harness.requests
    # Bounds what one message can cost in output tokens (threat model, API key cost abuse).
    assert json.loads(request.content)["generation_config"] == {"max_output_tokens": 1024}


def test_the_schema_sent_to_gemini_has_no_array_caps_it_cannot_compile(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))

    harness.provider.parse(MESSAGE, {})

    (request,) = harness.requests
    assert "maxItems" not in request.content.decode()


def test_provider_still_refuses_more_than_ten_actions(harness: Harness) -> None:
    answers = [{"type": "answer", "text": "ok"}] * 11
    harness.register(output_body({"schema_version": 2, "actions": answers}))

    with pytest.raises(ProviderError, match="invalid_output"):
        harness.provider.parse(MESSAGE, {})


def test_provider_refuses_a_v1_document(harness: Harness) -> None:
    harness.register(output_body(OUTPUT | {"schema_version": 1}))

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


CLARIFY = {"type": "clarify", "question": "Which drone?", "choices": ["Drone 1", "Drone 2"]}
ANSWER = {"type": "answer", "text": "Two drones are landed."}


@pytest.mark.parametrize(
    "actions",
    [[CLARIFY, LAND], [LAND, CLARIFY], [CLARIFY, CLARIFY]],
    ids=["clarify-then-write", "write-then-clarify", "two-questions"],
)
def test_clarify_must_be_alone_apart_from_answers(
    harness: Harness, actions: list[dict[str, Any]]
) -> None:
    harness.register(output_body(OUTPUT | {"actions": actions}))

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


def test_clarify_may_follow_an_answer(harness: Harness) -> None:
    output = OUTPUT | {"actions": [ANSWER, CLARIFY]}
    harness.register(output_body(output))

    assert harness.provider.parse(MESSAGE, {}) == output


def test_provider_rejects_coordinates_in_model_output(harness: Harness) -> None:
    output = OUTPUT | {"actions": [LAND | {"lat": 32.0}]}
    harness.register(output_body(output))

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (HTTPStatus.TOO_MANY_REQUESTS, "rate_limited"),
        (HTTPStatus.SERVICE_UNAVAILABLE, "http_5xx"),
        (HTTPStatus.BAD_REQUEST, "http_4xx"),
    ],
)
def test_provider_reports_upstream_errors(harness: Harness, status: int, code: str) -> None:
    harness.register({"error": "upstream error"}, status)

    with pytest.raises(ProviderError, match=f"^{code}$"):
        harness.provider.parse(MESSAGE, {})


def test_provider_never_retries(harness: Harness) -> None:
    harness.register({"error": "upstream error"}, HTTPStatus.SERVICE_UNAVAILABLE)

    with pytest.raises(ProviderError):
        harness.provider.parse(MESSAGE, {})

    assert len(harness.requests) == 1


@pytest.mark.parametrize(
    ("body", "code"),
    [({"status": "incomplete"}, "incomplete"), ({"status": "completed"}, "invalid_output")],
)
def test_provider_refuses_an_unusable_response(
    harness: Harness, body: dict[str, Any], code: str
) -> None:
    harness.register(body)

    with pytest.raises(ProviderError, match=f"^{code}$"):
        harness.provider.parse(MESSAGE, {})


def test_no_key_disables_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    assert GeminiConfig.from_env() is None


def test_fake_control_rejects_anonymous_registration(harness: Harness) -> None:
    response = harness.client.post("/control/replies", json={})

    assert response.status_code == HTTPStatus.UNAUTHORIZED


def test_unscripted_messages_are_refused(harness: Harness) -> None:
    with pytest.raises(ProviderError, match=r"^http_4xx$"):
        harness.provider.parse(MESSAGE, {})


def test_fake_consumes_a_reply_once(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))
    harness.provider.parse(MESSAGE, {})

    with pytest.raises(ProviderError, match=r"^http_4xx$"):
        harness.provider.parse(MESSAGE, {})


@pytest.fixture
def blocked_dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[GeminiProvider, Event]]:
    started, release = Event(), Event()

    def resolve(*args: Any, **kwargs: Any) -> list[Any]:
        started.set()
        release.wait(timeout=5)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    provider = GeminiProvider(GeminiConfig("e2e-fake-llm", "http://blocked.invalid", timeout_s=0.2))
    yield provider, started
    release.set()
    provider.close()


def test_deadline_does_not_wait_for_dns(blocked_dns: tuple[GeminiProvider, Event]) -> None:
    provider, started = blocked_dns
    before = time.monotonic()

    with pytest.raises(ProviderError, match=r"^timeout$"):
        provider.parse(MESSAGE, {})

    assert started.is_set()
    assert time.monotonic() - before < 2


@pytest.mark.parametrize(
    "action",
    [
        LAND | {"drone_id": "sbaaaaaaaaaa-d002\n"},
        LAND | {"type": "fly_to", "place_id": "azrieli-towers\n"},
    ],
)
def test_ids_cannot_end_with_a_newline(harness: Harness, action: dict[str, str]) -> None:
    harness.register(output_body(OUTPUT | {"actions": [action]}))

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


def test_model_json_cannot_repeat_a_member(harness: Harness) -> None:
    body = output_body(OUTPUT)
    text = body["steps"][0]["content"][0]["text"]
    body["steps"][0]["content"][0]["text"] = '{"actions":[],' + text[1:]
    harness.register(body)

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


def test_unexpected_model_tool_call_is_invalid_output(harness: Harness) -> None:
    harness.register(
        {
            "status": "requires_action",
            "steps": [{"type": "function_call", "name": "send_command", "arguments": {}}],
        }
    )

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


def test_history_goes_as_earlier_turns_before_the_current_message(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))
    earlier = Turn("Fly drone 2 to Sarona.", "Review and confirm.", ({"type": "fly_to"},))

    harness.provider.parse(MESSAGE, {"drones": []}, history=(earlier,))

    (request,) = harness.requests
    body = json.loads(request.content)
    steps = [(step["type"], json.loads(step["content"][0]["text"])) for step in body["input"]]
    assert steps == [
        ("user_input", {"message": "Fly drone 2 to Sarona."}),
        ("model_output", {"reply": "Review and confirm.", "proposed": [{"type": "fly_to"}]}),
        ("user_input", {"sandbox_data": {"drones": []}, "message": MESSAGE}),
    ]
    assert "Fly drone 2 to Sarona." not in body["system_instruction"]


def test_hebrew_goes_unescaped_and_a_lone_surrogate_cannot_break_the_request() -> None:
    earlier = Turn("שלח את רחפן 2 לשרונה", "broken \ud800 reply")

    steps = input_steps("עכשיו תחזיר אותו הביתה", {}, (earlier,))

    body = json.dumps({"input": steps}, ensure_ascii=False).encode("utf-8")
    assert "שלח את רחפן 2".encode() in body
    assert b"broken ? reply" in body
