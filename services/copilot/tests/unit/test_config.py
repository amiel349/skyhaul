"""The copilot's settings: what ``CopilotConfig.from_env`` reads, its defaults, and the
settings that stop the start, whether they come from the environment or are passed in."""

import secrets
from unittest.mock import Mock

import pytest
from skyhaul_copilot import create_app
from skyhaul_copilot.budgets import GEMINI_LIMITS, VISITOR_LIMITS
from skyhaul_copilot.config import CopilotConfig
from skyhaul_copilot.edge import Edge
from skyhaul_copilot.gemini import DEFAULT_MODEL, DEFAULT_URL, TIMEOUT_S, GeminiConfig
from skyhaul_copilot.messages import MessageConfig

SETTINGS = (
    "FLEET_API_URL",
    "COPILOT_REDIS_PASSWORD",
    "REDIS_HOST",
    "REDIS_PORT",
    "GEMINI_API_KEY",
    "COPILOT_MODEL_URL",
    "COPILOT_MODEL",
    "COPILOT_GEMINI_RPM",
    "COPILOT_GEMINI_RPD",
    "COPILOT_GEMINI_COUNTRIES",
    "COPILOT_ALLOW_UNKNOWN_COUNTRY",
    "TRUSTED_EDGE",
    "EDGE_TOKEN",
)
EDGE_TOKEN = "e" * 32


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """No copilot setting but the three that have no default."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLEET_API_URL", "http://fleet/api/v1/")
    monkeypatch.setenv("COPILOT_REDIS_PASSWORD", secrets.token_urlsafe())
    monkeypatch.setenv("REDIS_HOST", "redis")
    return monkeypatch


def config(**changes: object) -> CopilotConfig:
    values: dict[str, object] = {
        "fleet_url": "http://fleet/api/v1/",
        "redis_password": secrets.token_urlsafe(),
    }
    return CopilotConfig(**{**values, **changes})  # type: ignore[arg-type]


def test_from_env_reads_every_setting(environment: pytest.MonkeyPatch) -> None:
    password, key = secrets.token_urlsafe(), secrets.token_urlsafe()
    for name, value in {
        "COPILOT_REDIS_PASSWORD": password,
        "REDIS_HOST": "cache",
        "REDIS_PORT": "6380",
        "GEMINI_API_KEY": key,
        "COPILOT_MODEL_URL": "http://fake-llm/v1beta/interactions",
        "COPILOT_MODEL": "a-model",
        "COPILOT_GEMINI_RPM": "3",
        "COPILOT_GEMINI_RPD": "40",
        "COPILOT_GEMINI_COUNTRIES": "IL, US",
        "TRUSTED_EDGE": "cloudflare",
        "EDGE_TOKEN": EDGE_TOKEN,
    }.items():
        environment.setenv(name, value)

    read = CopilotConfig.from_env()

    assert (read.fleet_url, read.redis_password, read.redis_host, read.redis_port) == (
        "http://fleet/api/v1/",
        password,
        "cache",
        6380,
    )
    assert read.gemini == GeminiConfig(key, "http://fake-llm/v1beta/interactions", "a-model")
    assert read.messages == MessageConfig(
        gemini_limits=(3, 40), gemini_countries=frozenset({"IL", "US"})
    )
    assert read.edge == Edge(EDGE_TOKEN)


def test_from_env_defaults(environment: pytest.MonkeyPatch) -> None:
    read = CopilotConfig.from_env()

    assert read.redis_port == 6379
    assert read.gemini is None  # no key: the rules parser answers
    assert read.messages == MessageConfig()
    assert read.messages.gemini_limits == GEMINI_LIMITS
    assert read.edge == Edge()
    assert read.visitor_limits == VISITOR_LIMITS
    assert GeminiConfig("k") == GeminiConfig("k", DEFAULT_URL, DEFAULT_MODEL, TIMEOUT_S)


def test_an_empty_redis_password_stops_the_start(environment: pytest.MonkeyPatch) -> None:
    environment.setenv("COPILOT_REDIS_PASSWORD", "")

    with pytest.raises(ValueError, match="COPILOT_REDIS_PASSWORD"):
        CopilotConfig.from_env()


def test_config_cannot_raise_verified_global_cap(environment: pytest.MonkeyPatch) -> None:
    environment.setenv("COPILOT_GEMINI_RPM", "10")

    with pytest.raises(ValueError, match="verified budget"):
        CopilotConfig.from_env()


def test_a_country_list_may_not_name_a_country_gemini_cannot_serve(
    environment: pytest.MonkeyPatch,
) -> None:
    environment.setenv("COPILOT_GEMINI_COUNTRIES", "IL,DE")

    with pytest.raises(ValueError, match="COPILOT_GEMINI_COUNTRIES"):
        CopilotConfig.from_env()


@pytest.mark.parametrize(
    ("build", "named"),
    [
        pytest.param(lambda: MessageConfig(gemini_limits=(10, 300)), "verified budget", id="cap"),
        pytest.param(
            lambda: MessageConfig(gemini_countries=frozenset({"DE"})),
            "COPILOT_GEMINI_COUNTRIES",
            id="country",
        ),
        pytest.param(lambda: config(redis_password=""), "COPILOT_REDIS_PASSWORD", id="password"),
        pytest.param(lambda: config(visitor_limits=(0, 30)), "visitor limits", id="visitor"),
        pytest.param(
            lambda: config(
                edge=Edge(EDGE_TOKEN), messages=MessageConfig(allow_unknown_country=True)
            ),
            "COPILOT_ALLOW_UNKNOWN_COUNTRY",
            id="unknown country behind the edge",
        ),
    ],
)
def test_a_config_passed_in_is_held_to_the_same_checks(build: object, named: str) -> None:
    with pytest.raises(ValueError, match=named):
        build()  # type: ignore[operator]


def test_create_app_with_a_config_reads_no_environment_and_uses_every_setting(
    environment: pytest.MonkeyPatch,
) -> None:
    for name in SETTINGS:
        environment.delenv(name, raising=False)
    clients, budgets = Mock(), Mock()
    environment.setattr("skyhaul_copilot.redis.Redis", clients)
    environment.setattr("skyhaul_copilot.ChatBudgets", budgets)

    create_app(config(redis_host="cache", redis_port=6380, visitor_limits=(2, 3)))

    assert (clients.call_args.kwargs["host"], clients.call_args.kwargs["port"]) == ("cache", 6380)
    assert budgets.call_args.kwargs["visitor_limits"] == (2, 3)
