"""Exercise the message endpoint with a fake fleet and quota store."""

import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
import redis
from flask.testing import FlaskClient
from skyhaul_copilot import create_app
from skyhaul_copilot.gemini import ProviderError
from skyhaul_copilot.memory import Turn
from skyhaul_copilot.messages import BUSY, MessageConfig
from skyhaul_copilot.places import PLACES

PATH = "/api/v1/copilot/messages"
ANSWER = {"type": "answer", "text": "The drone is landed."}
MEMORY = "copilot:conv"
OWN = "sbaaaaaaaaaa-d001"
OTHER = "sbbbbbbbbbbb-d001"


@dataclass
class Fleet:
    user_id: UUID = field(default_factory=uuid4)
    flight_state: str = "LANDED"
    mission_id: UUID | None = None
    fail_commands: bool = False
    fail_abort: bool = False
    requests: list[httpx.Request] = field(default_factory=list)
    own_in_list: bool = True
    alerts_unavailable: bool = False
    drone_name: str = "Courier 1"
    alert_message: str = "Telemetry lost"
    # The own drone's open alerts, newest first; None gives the one LINK_LOST.
    own_alerts: list[dict[str, str]] | None = None
    home: dict[str, float] = field(default_factory=lambda: {"lat": 32.08})
    # More live-state fields, such as the position the time to destination needs.
    live: dict[str, object] = field(default_factory=dict)
    sandbox_state: str = "RUNNING"
    # A mission the fleet API returns by ID (GET /missions/{id}); others are 404.
    planned_id: UUID = field(default_factory=uuid4)
    planned_state: str = "PLANNED"

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            return self.dispatch(request)
        drone = {
            "id": OWN,
            "name": self.drone_name,
            "home": self.home,
            "state": {
                "flight_state": self.flight_state,
                "mission_id": str(uuid4()),
                "battery_pct": 80,
                **self.live,
            },
        }
        path = request.url.path
        if path.endswith("/auth/me"):
            data = {
                "id": str(self.user_id),
                "email": "demo@example.invalid",
                "role": "admin",
                "is_active": True,
            }
        elif path.endswith("/sandbox"):
            data = {"state": self.sandbox_state, "namespace": "sbaaaaaaaaaa", "drone_ids": [OWN]}
        elif path.endswith("/missions/" + str(self.planned_id)):
            data = {
                "id": str(self.planned_id),
                "drone_id": OWN,
                "state": self.planned_state,
                "name": "Harbor loop",
                "waypoints": [{"lat": 32.074, "lon": 34.7912, "altitude_m": 40.0}],
            }
        elif "/missions/" in path:
            return httpx.Response(404, json={"error": "not_found"})
        elif path.endswith("/missions"):
            data = {"items": []}
            if self.mission_id is not None and request.url.params.get("state") == "ACTIVE":
                data["items"] = [{"id": str(self.mission_id), "drone_id": OWN, "state": "ACTIVE"}]
        elif path.endswith("/drones"):
            data = {
                "items": ([drone] if self.own_in_list else [])
                + [
                    {"id": OTHER, "name": "Other sandbox", "state": None},
                    {"id": "staff-d001", "name": "Staff drone", "state": None},
                ]
            }
        elif path.endswith(f"/drones/{OWN}"):
            data = drone
        else:
            assert path.endswith("/alerts")
            if self.alerts_unavailable:
                return httpx.Response(503)
            if request.url.params.get("drone_id") == OWN and self.own_alerts is not None:
                data = {"items": self.own_alerts}
            elif request.url.params.get("drone_id") == OWN:
                data = {
                    "items": [
                        {
                            "drone_id": OWN,
                            "code": "LINK_LOST",
                            "severity": "WARNING",
                            "message": self.alert_message,
                            "acknowledged_by": str(uuid4()),
                        },
                    ]
                }
            else:
                data = {
                    "items": [{"drone_id": OTHER, "code": "LOW_BATTERY"}] * 100,
                    "next_cursor": "staff-more",
                }
        return httpx.Response(200, json=data)

    def dispatch(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}

        def command(kind: str) -> dict[str, str]:
            return {"type": kind, "drone_id": OWN, "id": str(uuid4())}

        if request.url.path.endswith("/commands"):
            return (
                httpx.Response(503)
                if self.fail_commands
                else httpx.Response(202, json=command(body["type"]))
            )
        if request.url.path.endswith("/start"):
            launch = [command("ARM")] if self.flight_state == "LANDED" else []
            return httpx.Response(
                202,
                json={
                    "mission": {"id": str(self.planned_id), "drone_id": OWN},
                    "commands": [*launch, command("START_MISSION")],
                },
            )
        if request.url.path.endswith("/abort"):
            if self.fail_abort:
                return httpx.Response(503)
            return httpx.Response(
                202,
                json={
                    "mission": {"id": str(self.mission_id), "drone_id": OWN},
                    "commands": [command("RETURN_HOME")],
                },
            )
        assert request.url.path.endswith("/missions")
        launch_commands = [command("ARM")] if self.flight_state == "LANDED" else []
        launch_commands.append(command("START_MISSION"))
        return httpx.Response(
            201,
            json={
                "mission": {"id": str(uuid4()), "drone_id": OWN},
                "commands": launch_commands if body["start"] else [],
            },
        )

    @property
    def writes(self) -> list[httpx.Request]:
        return [request for request in self.requests if request.method == "POST"]


class Lists:
    """The Redis list commands memory uses, in memory: enough to run the real Conversations."""

    def __init__(self) -> None:
        self.data: dict[str, list[bytes]] = {}
        self.ttl: dict[str, int] = {}

    def lrange(self, key: str, start: int, end: int) -> list[bytes]:
        rows = self.data.get(key, [])
        return rows[start:] if end == -1 else rows[start : end + 1]

    def delete(self, key: str) -> int:
        return int(self.data.pop(key, None) is not None)

    def pipeline(self, *, transaction: bool) -> "ListTransaction":
        assert transaction
        return ListTransaction(self)


@dataclass
class ListTransaction:
    lists: Lists
    queued: list[Callable[[], None]] = field(default_factory=list)

    def __enter__(self) -> "ListTransaction":
        return self

    def __exit__(self, *_: object) -> None:
        self.queued.clear()

    def rpush(self, key: str, value: str) -> None:
        self.queued.append(lambda: self.lists.data.setdefault(key, []).append(value.encode()))

    def ltrim(self, key: str, start: int, end: int) -> None:
        assert end == -1
        self.queued.append(lambda: self.lists.data.__setitem__(key, self.lists.data[key][start:]))

    def expire(self, key: str, seconds: int) -> None:
        self.queued.append(lambda: self.lists.ttl.__setitem__(key, seconds))

    def execute(self) -> None:
        for command in self.queued:
            command()


@dataclass
class Chat:
    client: FlaskClient
    fleet: Fleet
    redis: Mock
    model: Mock
    token: str
    memory: Lists

    def post(
        self,
        text: str,
        *,
        consent: bool = False,
        map_point: dict[str, float] | None = None,
        edge: dict[str, str] | None = None,
    ) -> Any:
        body: dict[str, object] = {"text": text, "adult_notice_accepted": consent}
        if map_point is not None:
            body["map_point"] = map_point
        return self.client.post(PATH, json=body, headers=self.headers | (edge or {}))

    def confirm(self, proposal_id: str) -> Any:
        return self.client.post(
            f"/api/v1/copilot/proposals/{proposal_id}/confirm", headers=self.headers
        )

    def new_chat(self, headers: dict[str, str] | None = None) -> Any:
        return self.client.delete(
            "/api/v1/copilot/conversation",
            headers=self.headers if headers is None else headers,
        )

    @property
    def history(self) -> Any:
        """The turns the model got with its last call."""
        return self.model.parse.call_args.kwargs["history"]

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "X-Country": "US"}


@pytest.fixture
def app_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLEET_API_URL", "http://fleet/api/v1/")
    monkeypatch.setenv("REDIS_HOST", "redis")
    monkeypatch.setenv("COPILOT_REDIS_PASSWORD", secrets.token_urlsafe())
    for option in (
        "COPILOT_ALLOW_UNKNOWN_COUNTRY",
        "COPILOT_GEMINI_RPM",
        "COPILOT_GEMINI_RPD",
        "COPILOT_GEMINI_COUNTRIES",
        "TRUSTED_EDGE",
        "EDGE_TOKEN",
    ):
        monkeypatch.delenv(option, raising=False)


@pytest.fixture
def chat_factory(app_environment: None, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Chat]:
    fleet, quota, model = Fleet(), Mock(return_value=0), Mock()
    model.parse.return_value = {"actions": [{"type": "answer", "text": "The drone is landed."}]}
    monkeypatch.setenv("GEMINI_API_KEY", secrets.token_urlsafe())
    monkeypatch.setattr(redis.Redis, "eval", quota)
    records: dict[str, bytes] = {}

    def store(key: str, value: str, **_: Any) -> bool:
        records[key] = value.encode()
        return True

    monkeypatch.setattr(redis.Redis, "set", Mock(side_effect=store))
    monkeypatch.setattr(redis.Redis, "getdel", Mock(side_effect=lambda key: records.pop(key, None)))
    monkeypatch.setattr(redis.Redis, "time", Mock(return_value=(1796301000, 0)))
    memory = Lists()
    for command in ("lrange", "delete", "pipeline"):
        monkeypatch.setattr(redis.Redis, command, Mock(side_effect=getattr(memory, command)))
    monkeypatch.setattr("skyhaul_copilot.GeminiProvider", Mock(return_value=model))

    def build(*, opt_in: bool = False, edge_token: str | None = None) -> Chat:
        if opt_in:
            monkeypatch.setenv("COPILOT_ALLOW_UNKNOWN_COUNTRY", "true")
        if edge_token:
            monkeypatch.setenv("TRUSTED_EDGE", "cloudflare")
            monkeypatch.setenv("EDGE_TOKEN", edge_token)
        client = create_app(transport=httpx.MockTransport(fleet.respond)).test_client()
        return Chat(client, fleet, quota, model, secrets.token_urlsafe(), memory)

    return build


@pytest.fixture
def chat(chat_factory: Any) -> Chat:
    return chat_factory(opt_in=True)


def test_unknown_country_defaults_to_rules(chat_factory: Any) -> None:
    chat = chat_factory()

    response = chat.post("How many drones?", consent=True)

    assert response.json == {"kind": "text", "text": "Drones in your sandbox: 1."}
    chat.model.parse.assert_not_called()


EDGE_TOKEN = secrets.token_urlsafe(32)


@pytest.mark.parametrize(("country", "uses_model"), [("US", True), ("DE", False), ("CN", False)])
def test_behind_the_edge_the_visitors_country_decides_the_model(
    chat_factory: Any, country: str, uses_model: bool
) -> None:
    chat = chat_factory(edge_token=EDGE_TOKEN)

    chat.post(
        "How many drones?",
        consent=True,
        edge={"X-Skyhaul-Country": country, "X-Skyhaul-Edge": EDGE_TOKEN},
    )

    assert chat.model.parse.called is uses_model


@pytest.mark.parametrize(("country", "uses_model"), [("IL", True), ("US", False)])
def test_a_country_list_keeps_gemini_to_those_countries(
    chat_factory: Any, monkeypatch: pytest.MonkeyPatch, country: str, uses_model: bool
) -> None:
    monkeypatch.setenv("COPILOT_GEMINI_COUNTRIES", "IL")
    chat = chat_factory(edge_token=EDGE_TOKEN)

    chat.post(
        "How many drones?",
        consent=True,
        edge={"X-Skyhaul-Country": country, "X-Skyhaul-Edge": EDGE_TOKEN},
    )

    assert chat.model.parse.called is uses_model


def test_a_country_list_may_not_name_a_country_gemini_cannot_serve(
    chat_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COPILOT_GEMINI_COUNTRIES", "IL,DE")

    with pytest.raises(ValueError, match="COPILOT_GEMINI_COUNTRIES"):
        chat_factory(edge_token=EDGE_TOKEN)


def test_a_country_sent_without_nginxs_secret_gets_rules(chat_factory: Any) -> None:
    chat = chat_factory(edge_token=EDGE_TOKEN)

    chat.post("How many drones?", consent=True, edge={"X-Skyhaul-Country": "US"})

    chat.model.parse.assert_not_called()


def test_model_requires_adult_notice(chat: Chat) -> None:
    chat.post("How many drones?")

    chat.model.parse.assert_not_called()


def test_eligible_request_can_answer_from_model(chat: Chat) -> None:
    response = chat.post("Is it landed?", consent=True)

    assert response.json == {"kind": "text", "text": "The drone is landed."}


def test_model_gets_only_allowlisted_sandbox_fields(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)

    _, context = chat.model.parse.call_args.args
    assert context["drones"] == [
        {
            "id": OWN,
            "name": "Sandbox drone 1",
            "state": {"flight_state": "LANDED", "battery_pct": 80},
        }
    ]
    assert context["recent_alerts"] == (
        {"drone_id": OWN, "code": "LINK_LOST", "severity": "WARNING"},
    )
    assert {k for place in context["places"] for k in place} == {"id", "name", "name_he", "aliases"}


def test_repeated_mission_failures_do_not_hide_a_low_battery_from_the_model(chat: Chat) -> None:
    failed = {"drone_id": OWN, "code": "MISSION_FAILED", "severity": "WARNING"}
    chat.fleet.own_alerts = [
        {**failed, "raised_at": "2026-12-14T10:03:00Z"},
        {**failed, "raised_at": "2026-12-14T10:02:00Z"},
        {**failed, "raised_at": "2026-12-14T10:01:00Z"},
        {
            "drone_id": OWN,
            "code": "LOW_BATTERY",
            "severity": "WARNING",
            "raised_at": "2026-12-14T10:00:00Z",
        },
    ]

    chat.post("Is it landed?", consent=True)

    _, context = chat.model.parse.call_args.args
    assert context["recent_alerts"] == (
        {"drone_id": OWN, "code": "MISSION_FAILED", "severity": "WARNING"},
        {"drone_id": OWN, "code": "LOW_BATTERY", "severity": "WARNING"},
    )


def fly_south_of_azrieli(fleet: Fleet, lat: float = 32.065) -> None:
    """Live state for an ETA: 0.009 degrees south of Azrieli Towers is 200 s at 5 m/s."""
    fleet.home = {"lat": 32.065, "lon": 34.7912}
    fleet.live = {
        "link": "UP",
        "position": {"lat": lat, "lon": 34.7912, "altitude_m": 0.0},
        "cruise_mps": 5.0,
        "est_remaining_s": 1500,
    }


def test_model_gets_the_servers_times_but_never_the_home_point(chat: Chat) -> None:
    fly_south_of_azrieli(chat.fleet)

    chat.post("How long to Azrieli?", consent=True)

    _, context = chat.model.parse.call_args.args
    (drone,) = context["drones"]
    # Landed: a 40 m climb at 3 m/s, then 200 s, as on the card.
    assert drone["to_places"]["azrieli-towers"] == {"distance_m": 1000, "eta": "about 4 min"}
    # The drone stands at home: the model learns that, but not the home's coordinates.
    assert (drone["position"]["at"], "home" in drone) == ("home", False)


def test_the_proposal_card_carries_the_time_to_destination(chat: Chat) -> None:
    fly_south_of_azrieli(chat.fleet)

    response = chat.post("Send drone 1 to Azrieli")

    # Landed: a 40 m climb at 3 m/s, then 200 s.
    (step,) = response.json["steps"]
    assert (step["eta_s"], step["stop_eta_s"]) == (213, [213])


def test_snapshot_reads_use_the_callers_token(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)

    assert {request.headers["Authorization"] for request in chat.fleet.requests} == {
        chat.headers["Authorization"]
    }


def test_admin_finds_its_drone_beyond_the_first_page(chat: Chat) -> None:
    chat.fleet.own_in_list = False

    response = chat.post("How many drones?")

    assert response.json["text"] == "Drones in your sandbox: 1."


def test_rules_resolve_named_place_to_a_movement_request(chat: Chat) -> None:
    response = chat.post("Send drone 1 to Azrieli")

    assert response.json["steps"][0]["operation"] == "create_and_start_mission"
    assert {request.method for request in chat.fleet.requests} == {"GET"}


def test_rules_offer_catalog_for_an_unknown_place(chat: Chat) -> None:
    response = chat.post("Send drone 1 to Jaffa")

    assert response.json["text"].startswith("I can only fly to these places")


@pytest.mark.parametrize("drone_id", [OTHER, "sbaaaaaaaaaa-d009"])
def test_model_cannot_select_a_drone_outside_the_current_fleet(chat: Chat, drone_id: str) -> None:
    chat.model.parse.return_value = {"actions": [{"type": "land", "drone_id": drone_id}]}

    response = chat.post("Land it", consent=True)

    assert response.json["text"] == "Choose a drone in your running sandbox."


@pytest.mark.parametrize(
    "action",
    [
        {"type": "fly_to", "drone_id": OWN, "place_id": "jaffa"},
        {"type": "plan_mission", "drone_id": OWN, "place_ids": ["azrieli-towers", "jaffa"]},
    ],
)
def test_model_must_choose_places_from_catalog(chat: Chat, action: dict[str, object]) -> None:
    chat.model.parse.return_value = {"actions": [action]}

    response = chat.post("Fly there", consent=True)

    assert response.json["text"].startswith("I can only fly to these places")


@pytest.mark.parametrize(
    "code", ["timeout", "unavailable", "http_5xx", "http_4xx", "rate_limited", "incomplete"]
)
def test_provider_failures_use_rules_and_say_chat_is_busy(chat: Chat, code: str) -> None:
    chat.model.parse.side_effect = ProviderError(code)

    response = chat.post("How many drones?", consent=True)

    assert response.json["text"] == f"{BUSY}\nDrones in your sandbox: 1."


@pytest.mark.parametrize("code", ["timeout", "unavailable", "http_5xx"])
def test_a_call_with_no_answer_is_retried_once(chat: Chat, code: str) -> None:
    chat.model.parse.side_effect = [ProviderError(code), {"actions": [ANSWER]}]

    response = chat.post("Is it landed?", consent=True)

    assert response.json["text"] == ANSWER["text"]
    # One visitor charge, and a global slot for each attempt.
    assert chat.redis.call_count == 3


@pytest.mark.parametrize("code", ["rate_limited", "incomplete", "invalid_output", "http_4xx"])
def test_a_call_that_got_an_answer_is_not_retried(chat: Chat, code: str) -> None:
    chat.model.parse.side_effect = ProviderError(code)

    chat.post("How many drones?", consent=True)

    chat.model.parse.assert_called_once()


def test_the_retry_needs_a_global_slot(chat: Chat) -> None:
    chat.redis.side_effect = [0, 0, 10]
    chat.model.parse.side_effect = ProviderError("timeout")

    response = chat.post("How many drones?", consent=True)

    chat.model.parse.assert_called_once()
    assert response.json["text"].startswith(BUSY)


def test_each_failed_attempt_logs_its_reason(chat: Chat, caplog: pytest.LogCaptureFixture) -> None:
    chat.model.parse.side_effect = [ProviderError("timeout"), ProviderError("http_5xx")]

    chat.post("How many drones?", consent=True)

    assert "attempt=1 code=timeout" in caplog.text
    assert "attempt=2 code=http_5xx" in caplog.text


def test_rules_without_consent_do_not_say_busy(chat: Chat) -> None:
    response = chat.post("Send it back")

    assert not response.json["text"].startswith(BUSY)


@pytest.mark.parametrize(
    ("code", "reply"),
    [
        ("invalid_output", "I didn't understand. Try: Send drone 1 to Azrieli Towers."),
    ],
)
def test_invalid_or_refused_output_does_not_trigger_fallback(
    chat: Chat, code: str, reply: str
) -> None:
    chat.model.parse.side_effect = ProviderError(code)

    response = chat.post("How many drones?", consent=True)

    assert response.json["text"] == reply


def test_global_model_limit_uses_rules(chat: Chat) -> None:
    chat.redis.side_effect = [0, 10]

    response = chat.post("How many drones?", consent=True)

    assert response.json["text"] == f"{BUSY}\nDrones in your sandbox: 1."
    chat.model.parse.assert_not_called()


def test_visitor_limit_signals_when_to_retry(chat: Chat) -> None:
    chat.redis.return_value = 42

    response = chat.post("How many drones?", consent=True)

    assert (response.status_code, response.json["code"], response.headers["Retry-After"]) == (
        429,
        "chat_limit_reached",
        "42",
    )


def test_redis_unavailable_refuses_the_message(chat: Chat) -> None:
    chat.redis.side_effect = redis.ConnectionError()

    response = chat.post("How many drones?")

    assert response.status_code == 503


@pytest.mark.parametrize(
    "data",
    [
        b"{}",
        b'{"text":" "}',
        b'{"text":1}',
        b'{"text":"one","text":"two"}',
        b'{"text":"hi","adult_notice_accepted":"true"}',
        b'{"text":"hi","country":"US"}',
        b'{"text":"\\ud800"}',
        json.dumps({"text": "x" * 501}).encode(),
        json.dumps({"text": "x" * 17_000}).encode(),
    ],
)
def test_invalid_messages_are_refused(chat: Chat, data: bytes) -> None:
    response = chat.client.post(
        PATH, headers=chat.headers, data=data, content_type="application/json"
    )

    assert response.status_code == 422


def test_config_cannot_raise_verified_global_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COPILOT_GEMINI_RPM", "10")

    with pytest.raises(ValueError, match="verified budget"):
        MessageConfig.from_env()


def test_failing_model_call_was_charged_before_dispatch(chat: Chat) -> None:
    sequence = Mock()
    sequence.attach_mock(chat.redis, "reserve")
    sequence.attach_mock(chat.model.parse, "parse")
    chat.model.parse.side_effect = ProviderError("timeout")

    chat.post("How many drones?", consent=True)

    assert [entry[0] for entry in sequence.mock_calls] == [
        "reserve",
        "reserve",
        "parse",
        "reserve",
        "parse",
    ]


def test_rules_explain_unsupported_chat(chat: Chat) -> None:
    response = chat.post("Send it back")

    assert response.json["text"].startswith("Chat understands simple commands only right now.")


def test_message_logging_never_includes_user_or_model_text(
    chat: Chat, caplog: pytest.LogCaptureFixture
) -> None:
    chat.model.parse.return_value = {"actions": [{"type": "answer", "text": "model text marker"}]}

    chat.post("private message marker", consent=True)

    line = next(record.message for record in caplog.records if record.name == "skyhaul_copilot")
    assert "provider=gemini" in line
    assert "code=answer" in line
    assert not any(
        marker in caplog.text
        for marker in ("private message marker", "model text marker", chat.token)
    )


def test_model_context_omits_sensitive_fleet_text(chat: Chat) -> None:
    chat.fleet.drone_name = "alice@example.invalid"
    chat.fleet.alert_message = "Device log from 192.0.2.2"

    chat.post("Is it landed?", consent=True)

    _, context = chat.model.parse.call_args.args
    serialized = json.dumps(context)
    assert "alice@example.invalid" not in serialized
    assert "192.0.2.2" not in serialized


def test_alert_outage_allows_rules_without_charging_the_model(chat: Chat) -> None:
    chat.fleet.alerts_unavailable = True

    response = chat.post("How many drones?", consent=True)

    assert response.json["text"] == f"{BUSY}\nDrones in your sandbox: 1."
    chat.redis.assert_called_once()
    chat.model.parse.assert_not_called()


def test_genuine_model_refusal_is_displayed_without_retry(chat: Chat) -> None:
    chat.model.parse.return_value = {
        "actions": [{"type": "answer", "text": "I can't help with that."}]
    }

    response = chat.post("How many drones?", consent=True)

    assert response.json["text"] == "I can't help with that."


@pytest.fixture
def landed_proposal(chat: Chat) -> str:
    result = chat.post("Send drone 1 to Azrieli")
    assert result.status_code == 200
    return str(result.json["proposal_id"])


@pytest.fixture
def patrol_proposal(chat: Chat) -> str:
    chat.fleet.flight_state = "FLYING"
    chat.fleet.mission_id = uuid4()
    result = chat.post("Send drone 1 to Azrieli")
    assert result.status_code == 200
    return str(result.json["proposal_id"])


def test_confirm_dispatches_one_stop_mission(chat: Chat, landed_proposal: str) -> None:
    result = chat.confirm(landed_proposal)

    assert result.status_code == 200
    (request,) = chat.fleet.writes
    assert request.url.path == "/api/v1/missions"
    assert json.loads(request.content) == {
        "drone_id": OWN,
        "start": True,
        "expected_flight_state": "LANDED",
        "waypoints": [
            {
                "lat": PLACES["azrieli-towers"].lat,
                "lon": PLACES["azrieli-towers"].lon,
                "altitude_m": 40.0,
            }
        ],
    }


def test_confirm_accepts_a_proposal_whose_estimate_changed(chat: Chat) -> None:
    fly_south_of_azrieli(chat.fleet)
    proposal_id = chat.post("Send drone 1 to Azrieli").json["proposal_id"]
    # The drone drifted 100 m: a new estimate, but the same operation.
    fly_south_of_azrieli(chat.fleet, lat=32.0659)

    result = chat.confirm(proposal_id)

    assert result.status_code == 200


def test_confirm_uses_a_step_idempotency_key(chat: Chat, landed_proposal: str) -> None:
    chat.confirm(landed_proposal)

    (request,) = chat.fleet.writes
    assert request.headers["Idempotency-Key"] == f"copilot-{UUID(landed_proposal).hex}-0"


def test_confirm_forwards_the_callers_token(chat: Chat, landed_proposal: str) -> None:
    chat.confirm(landed_proposal)

    (request,) = chat.fleet.writes
    assert request.headers["Authorization"] == chat.headers["Authorization"]


def test_other_user_cannot_read_or_consume_proposal(chat: Chat, landed_proposal: str) -> None:
    owner_id = chat.fleet.user_id
    chat.fleet.user_id = uuid4()

    foreign = chat.confirm(landed_proposal)
    chat.fleet.user_id = owner_id
    own = chat.confirm(landed_proposal)

    assert (foreign.status_code, own.status_code) == (404, 200)


def test_consumed_proposal_returns_404(chat: Chat, landed_proposal: str) -> None:
    chat.confirm(landed_proposal)

    second = chat.confirm(landed_proposal)

    assert second.status_code == 404


def test_confirmation_refuses_changed_flight_steps(chat: Chat, landed_proposal: str) -> None:
    chat.fleet.flight_state = "HOVERING"

    result = chat.confirm(landed_proposal)

    assert result.status_code == 409
    assert chat.fleet.writes == []


def test_confirm_rejects_a_different_active_mission(chat: Chat, patrol_proposal: str) -> None:
    chat.fleet.mission_id = uuid4()

    result = chat.confirm(patrol_proposal)

    assert result.status_code == 409
    assert chat.fleet.writes == []


def test_patrol_proposal_displays_ordered_steps(chat: Chat) -> None:
    chat.fleet.flight_state, chat.fleet.mission_id = "FLYING", uuid4()

    result = chat.post("Send drone 1 to Azrieli")

    assert [step["operation"] for step in result.json["steps"]] == ["abort_return_home", "goto"]
    assert "patrol" in result.json["steps"][0]["description"]
    assert "Azrieli Towers" in result.json["steps"][1]["description"]


def test_patrol_confirm_sends_abort_before_goto(chat: Chat, patrol_proposal: str) -> None:
    chat.confirm(patrol_proposal)

    assert [request.url.path for request in chat.fleet.writes] == [
        f"/api/v1/missions/{chat.fleet.mission_id}/abort",
        f"/api/v1/drones/{OWN}/commands",
    ]


def test_partial_failure_preserves_the_abort_command(chat: Chat, patrol_proposal: str) -> None:
    chat.fleet.fail_commands = True

    result = chat.confirm(patrol_proposal)

    assert result.status_code == 200
    (abort,) = result.json["accepted"]
    assert abort["step"]["operation"] == "abort_return_home"
    assert len(abort["command_ids"]) == 1
    assert result.json["failed"]["step"]["operation"] == "goto"


def test_first_dispatch_failure_reports_an_empty_accepted_list(chat: Chat) -> None:
    chat.fleet.flight_state = "HOVERING"
    result = chat.post("Send drone 1 to Azrieli")
    chat.fleet.fail_commands = True

    answer = chat.confirm(result.json["proposal_id"])

    assert answer.status_code == 200
    assert answer.json["accepted"] == []
    assert answer.json["failed"]["step"]["operation"] == "goto"


def test_planning_a_mission_does_not_launch_it(chat: Chat) -> None:
    result = chat.post("Plan a mission for drone 1 to Azrieli")

    confirmed = chat.confirm(result.json["proposal_id"])

    (request,) = chat.fleet.writes
    assert json.loads(request.content)["start"] is False
    assert confirmed.json["accepted"][0]["command_ids"] == []


@pytest.mark.parametrize(
    ("message", "kind"), [("Land drone 1", "LAND"), ("Return drone 1 home", "RETURN_HOME")]
)
def test_single_movement_uses_the_matching_fleet_command(
    chat: Chat, message: str, kind: str
) -> None:
    chat.fleet.flight_state = "HOVERING"
    result = chat.post(message)

    chat.confirm(result.json["proposal_id"])

    (request,) = chat.fleet.writes
    assert json.loads(request.content)["type"] == kind


def test_unknown_state_does_not_propose_flight(chat: Chat) -> None:
    chat.fleet.flight_state = "UNKNOWN"

    result = chat.post("Send drone 1 to Azrieli")

    assert result.json["kind"] == "text"
    assert "isn't ready" in result.json["text"]


def test_two_flights_for_the_same_drone_do_not_propose_a_plan(chat: Chat) -> None:
    chat.model.parse.return_value = {
        "actions": [
            {"type": "fly_to", "drone_id": OWN, "place_id": "azrieli-towers"},
            {"type": "fly_to", "drone_id": OWN, "place_id": "sarona-market"},
        ]
    }

    answer = chat.post("Fly drone 1 to Azrieli and then Sarona", consent=True)

    assert answer.json == {"kind": "text", "text": "Ask for one movement at a time for each drone."}


def test_a_failed_dispatch_skips_later_confirmed_steps(chat: Chat, patrol_proposal: str) -> None:
    chat.fleet.fail_abort = True

    chat.confirm(patrol_proposal)

    (request,) = chat.fleet.writes
    assert json.loads(request.content)["action"] == "RETURN_HOME"


def test_confirm_refuses_when_redis_is_unavailable(
    chat: Chat,
    landed_proposal: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(redis.Redis, "getdel", Mock(side_effect=redis.ConnectionError()))

    result = chat.confirm(landed_proposal)

    assert result.status_code == 503
    assert chat.fleet.writes == []


def test_proposal_returns_503_when_redis_cannot_save_it(
    chat: Chat,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(redis.Redis, "set", Mock(side_effect=redis.ConnectionError()))

    response = chat.post("Send drone 1 to Azrieli")

    assert response.status_code == 503


def test_the_next_message_gets_the_earlier_turn_as_history(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)

    chat.post("And now?", consent=True)

    assert chat.history == (Turn("Is it landed?", "The drone is landed."),)


def test_memory_keeps_only_the_types_and_ids_of_a_proposal(chat: Chat) -> None:
    chat.model.parse.return_value = {
        "actions": [{"type": "fly_to", "drone_id": OWN, "place_id": "azrieli-towers"}]
    }
    chat.post("Send it to Azrieli", consent=True)

    chat.post("Now send it home", consent=True)

    (turn,) = chat.history
    assert turn.actions == ({"type": "fly_to", "drone_id": OWN, "place_id": "azrieli-towers"},)
    stored = chat.memory.data[f"{MEMORY}:{chat.fleet.user_id}:sbaaaaaaaaaa"][0]
    assert set(json.loads(stored)) == {"user", "reply", "actions"}


def test_memory_keeps_six_turns_with_a_fifteen_minute_ttl(chat: Chat) -> None:
    for index in range(8):
        chat.post(f"Message {index}", consent=True)

    key = f"{MEMORY}:{chat.fleet.user_id}:sbaaaaaaaaaa"
    assert [json.loads(row)["user"] for row in chat.memory.data[key]] == [
        f"Message {index}" for index in range(2, 8)
    ]
    assert chat.memory.ttl[key] == 900


def test_a_message_that_may_not_go_to_gemini_is_not_remembered(chat: Chat) -> None:
    chat.post("private rules-only text")

    chat.post("Is it landed?", consent=True)

    assert chat.history == ()


def test_another_user_does_not_get_the_owners_history(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)
    chat.fleet.user_id = uuid4()

    chat.post("And now?", consent=True)

    assert chat.history == ()


def test_new_chat_forgets_the_turns(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)

    response = chat.new_chat()
    chat.post("And now?", consent=True)

    assert (response.status_code, response.data) == (204, b"")
    assert chat.history == ()


def test_new_chat_is_idempotent(chat: Chat) -> None:
    chat.new_chat()

    assert chat.new_chat().status_code == 204


def test_new_chat_requires_a_signed_in_owner(chat: Chat) -> None:
    assert chat.new_chat(headers={}).status_code == 401


def test_new_chat_requires_a_running_sandbox(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)
    chat.fleet.sandbox_state = "STOPPED"

    response = chat.new_chat()

    assert response.status_code == 403
    assert chat.memory.data


def test_new_chat_returns_503_when_redis_is_down(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(redis.Redis, "delete", Mock(side_effect=redis.ConnectionError()))

    assert chat.new_chat().status_code == 503


def test_a_busy_fallback_proposal_is_remembered_with_its_actions(chat: Chat) -> None:
    chat.model.parse.side_effect = [ProviderError("rate_limited"), {"actions": [ANSWER]}]
    chat.post("Send drone 1 to Azrieli", consent=True)

    chat.post("Same for drone 2", consent=True)

    (turn,) = chat.history
    assert turn.reply.startswith(BUSY)
    assert turn.actions == ({"type": "fly_to", "drone_id": OWN, "place_id": "azrieli-towers"},)


CLARIFY = {"type": "clarify", "question": "Which museum?", "choices": ["Palmach Museum", "Muza"]}


def test_a_question_back_comes_with_its_choices(chat: Chat) -> None:
    chat.model.parse.return_value = {"actions": [CLARIFY]}

    response = chat.post("Fly drone 1 to the museum", consent=True)

    assert response.json == {
        "kind": "text",
        "text": "Which museum?",
        "clarify": {"question": "Which museum?", "choices": ["Palmach Museum", "Muza"]},
    }


def test_a_clicked_choice_reaches_the_model_with_the_question_it_answers(chat: Chat) -> None:
    chat.model.parse.return_value = {"actions": [CLARIFY]}
    chat.post("Fly drone 1 to the museum", consent=True)

    chat.post("Palmach Museum", consent=True)

    (turn,) = chat.history
    assert turn.reply == "Choices: Palmach Museum | Muza\nWhich museum?"


def test_a_long_answer_beside_a_question_cannot_push_its_choices_out_of_memory(
    chat: Chat,
) -> None:
    choices = [f"{n} " + "c" * 78 for n in range(1, 5)]
    question = {"type": "clarify", "question": "q" * 300, "choices": choices}
    chat.model.parse.return_value = {"actions": [{"type": "answer", "text": "a" * 1000}, question]}
    chat.post("Fly drone 1 somewhere nice", consent=True)

    chat.post(choices[2], consent=True)

    (turn,) = chat.history
    assert turn.reply.startswith("Choices: " + " | ".join(choices) + "\n" + "q")


def start_mission(chat: Chat) -> str:
    chat.model.parse.return_value = {
        "actions": [{"type": "start_mission", "mission_id": str(chat.fleet.planned_id)}]
    }
    response = chat.post("Launch the harbor loop", consent=True)
    assert response.json["steps"][0]["operation"] == "start_mission"
    return str(response.json["proposal_id"])


def test_confirm_starts_the_planned_mission(chat: Chat) -> None:
    proposal_id = start_mission(chat)

    result = chat.confirm(proposal_id)

    (request,) = chat.fleet.writes
    assert request.url.path == f"/api/v1/missions/{chat.fleet.planned_id}/start"
    assert result.json["accepted"][0]["mission_id"] == str(chat.fleet.planned_id)


def test_confirm_refuses_a_mission_that_started_since_the_card(chat: Chat) -> None:
    proposal_id = start_mission(chat)
    chat.fleet.planned_state = "ACTIVE"

    result = chat.confirm(proposal_id)

    assert (result.status_code, chat.fleet.writes) == (409, [])


def test_a_mission_the_fleet_does_not_show_the_caller_is_refused(chat: Chat) -> None:
    chat.model.parse.return_value = {
        "actions": [{"type": "abort_mission", "mission_id": str(uuid4())}]
    }

    response = chat.post("Abort that mission", consent=True)

    assert response.json == {"kind": "text", "text": "Choose a mission of your running sandbox."}


PIN = {"lat": 32.0812, "lon": 34.8034}
FLY_HERE = {"type": "fly_to", "drone_id": OWN, "place_id": "map-pin"}


@pytest.mark.parametrize(
    "point",
    [
        {"lat": 32.2, "lon": 34.8},
        {"lat": 32.08, "lon": 34.78},
        {"lat": "32.08", "lon": 34.8},
        {"lat": True, "lon": 34.8},
        {"lat": 32.08},
        {"lat": 32.08, "lon": 34.8, "alt": 40},
        [32.08, 34.8],
        None,
    ],
    ids=["north", "west", "string", "boolean", "no-lon", "extra-key", "list", "null"],
)
def test_a_map_point_must_be_a_lat_lon_pair_inside_the_demo_area(chat: Chat, point: object) -> None:
    response = chat.client.post(
        PATH, json={"text": "Fly drone 1 here", "map_point": point}, headers=chat.headers
    )

    assert (response.status_code, response.json["message"]) == (
        422,
        "Pick a point inside the demo area.",
    )
    chat.redis.assert_not_called()


@pytest.mark.parametrize(
    "number", [b"NaN", b"Infinity", b"1" + b"0" * 400], ids=["nan", "infinity", "huge"]
)
def test_a_map_point_coordinate_must_be_a_finite_number(chat: Chat, number: bytes) -> None:
    data = b'{"text":"Fly drone 1 here","map_point":{"lat":' + number + b',"lon":34.8}}'

    response = chat.client.post(
        PATH, headers=chat.headers, data=data, content_type="application/json"
    )

    assert response.status_code == 422


def test_a_point_on_the_demo_area_edge_is_accepted(chat: Chat) -> None:
    bounds = json.loads(Path("contracts/geo/demo-area.v1.json").read_text())["bounds"]
    corner = {"lat": bounds["lat_max"], "lon": bounds["lon_min"]}

    assert chat.post("Is it landed?", map_point=corner).status_code == 200


def test_the_model_sees_the_clicked_point_only_as_the_place_map_pin(chat: Chat) -> None:
    fly_south_of_azrieli(chat.fleet)

    chat.post("How far is it to here?", consent=True, map_point=PIN)

    _, context = chat.model.parse.call_args.args
    pin = next(place for place in context["places"] if place["id"] == "map-pin")
    assert set(pin) == {"id", "name", "aliases", "closest_drone"}
    assert "map-pin" in context["drones"][0]["to_places"]
    sent = json.dumps(context)
    assert not any(str(coordinate) in sent for coordinate in PIN.values())


def test_without_a_map_point_the_model_gets_no_map_pin(chat: Chat) -> None:
    chat.post("Is it landed?", consent=True)

    _, context = chat.model.parse.call_args.args
    assert "map-pin" not in json.dumps(context)


def test_a_flight_to_the_map_pin_shows_the_point_and_flies_to_it(chat: Chat) -> None:
    chat.model.parse.return_value = {"actions": [FLY_HERE]}

    response = chat.post("Fly drone 1 here", consent=True, map_point=PIN)
    chat.confirm(response.json["proposal_id"])

    (step,) = response.json["steps"]
    assert "the point you picked on the map (32.0812, 34.8034)" in step["description"]
    (request,) = chat.fleet.writes
    assert json.loads(request.content)["waypoints"] == [{**PIN, "altitude_m": 40.0}]


def test_a_planned_mission_can_stop_at_the_map_pin(chat: Chat) -> None:
    stops = {"type": "plan_mission", "drone_id": OWN, "place_ids": ["sarona-market", "map-pin"]}
    chat.model.parse.return_value = {"actions": [stops]}

    response = chat.post("Plan Sarona then here for drone 1", consent=True, map_point=PIN)
    chat.confirm(response.json["proposal_id"])

    (request,) = chat.fleet.writes
    assert json.loads(request.content)["waypoints"][1] == {**PIN, "altitude_m": 40.0}


def test_the_map_pin_without_a_map_point_asks_for_a_click(chat: Chat) -> None:
    chat.model.parse.return_value = {"actions": [FLY_HERE]}

    response = chat.post("Fly drone 1 there again", consent=True)

    assert response.json == {
        "kind": "text",
        "text": "Pick a point with Pick on map first, then ask again.",
    }


def test_memory_keeps_the_map_pin_but_never_the_point(chat: Chat) -> None:
    chat.model.parse.return_value = {"actions": [FLY_HERE]}
    chat.post("Fly drone 1 here", consent=True, map_point=PIN)

    chat.post("And again", consent=True)

    (turn,) = chat.history
    assert turn.actions == (FLY_HERE,)
    stored = chat.memory.data[f"{MEMORY}:{chat.fleet.user_id}:sbaaaaaaaaaa"][0].decode()
    assert str(PIN["lat"]) not in stored


HERE_PHRASES = [
    "Fly drone 1 here",
    "fly drone 1 to here",
    "send drone 1 to there",
    "Fly drone 1 to this point",
    "Send drone 1 to the pin",
]


@pytest.mark.parametrize("text", HERE_PHRASES)
def test_the_rules_fly_here_with_a_map_point(chat: Chat, text: str) -> None:
    response = chat.post(text, map_point=PIN)

    assert "the point you picked on the map" in response.json["steps"][0]["description"]


@pytest.mark.parametrize("text", HERE_PHRASES)
def test_the_rules_ask_for_a_click_without_a_map_point(chat: Chat, text: str) -> None:
    response = chat.post(text)

    assert response.json["text"] == "Pick a point with Pick on map first, then ask again."
