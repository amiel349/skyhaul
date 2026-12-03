"""Provider contract against the scripted Interactions server, with no network."""

import json
import secrets
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from flask.testing import FlaskClient
from skyhaul_copilot.gemini import GeminiConfig, GeminiProvider, ProviderError

from tools.fake_llm.server import create_app as create_fake

MESSAGE = "Land drone 2."
LAND = {"type": "land", "drone_id": "sbaaaaaaaaaa-d002"}
OUTPUT = {"schema_version": 1, "actions": [LAND]}


@dataclass
class Harness:
    client: FlaskClient
    control: dict[str, str]
    provider: GeminiProvider
    requests: list[httpx.Request]

    def register(self, body: dict[str, Any], status: int = 200) -> None:
        result = self.client.post(
            "/control/replies",
            headers=self.control,
            json={"message": MESSAGE, "body": body, "status": status},
        )
        assert result.status_code == 201


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Harness:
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
    return Harness(fake, {"Authorization": f"Bearer {token}"}, provider, requests)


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
        ["answer"],
    ]


def test_provider_rejects_coordinates_in_model_output(harness: Harness) -> None:
    output = OUTPUT | {"actions": [LAND | {"lat": 32.0}]}
    harness.register(output_body(output))

    with pytest.raises(ProviderError, match=r"^invalid_output$"):
        harness.provider.parse(MESSAGE, {})


@pytest.mark.parametrize(("status", "code"), [(429, "rate_limited"), (503, "unavailable")])
def test_provider_reports_upstream_errors(harness: Harness, status: int, code: str) -> None:
    harness.register({"error": "upstream error"}, status)

    with pytest.raises(ProviderError, match=f"^{code}$"):
        harness.provider.parse(MESSAGE, {})


def test_provider_never_retries(harness: Harness) -> None:
    harness.register({"error": "upstream error"}, 503)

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

    assert response.status_code == 401


def test_unscripted_messages_are_refused(harness: Harness) -> None:
    with pytest.raises(ProviderError, match=r"^unavailable$"):
        harness.provider.parse(MESSAGE, {})


def test_fake_consumes_a_reply_once(harness: Harness) -> None:
    harness.register(output_body(OUTPUT))
    harness.provider.parse(MESSAGE, {})

    with pytest.raises(ProviderError, match=r"^unavailable$"):
        harness.provider.parse(MESSAGE, {})


def test_provider_times_out_the_whole_call(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    async def respond(_: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("The request should be cancelled by the deadline")

    monkeypatch.setattr("skyhaul_copilot.gemini.TIMEOUT_S", 0)
    provider = GeminiProvider(GeminiConfig("e2e-fake-llm"), transport=httpx.MockTransport(respond))

    with pytest.raises(ProviderError, match=r"^timeout$"):
        provider.parse(MESSAGE, {})
