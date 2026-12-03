from __future__ import annotations

import dataclasses

import pytest

from tests.infra.settings import REQUIRED, Settings, SettingsError
from tests.infra.timeouts import Timeouts


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "E2E_API_URL": "http://127.0.0.1:28000/",
        "E2E_WEB_URL": "http://127.0.0.1:28080",
        "E2E_ADMIN_EMAIL": "e2e-admin@example.com",
        "E2E_ADMIN_PASSWORD": "-".join(["canary", "admin", "0a1b2c"]),
        "E2E_DATABASE_URL": "postgresql://api:" + "canary-db-3d4e5f" + "@127.0.0.1:1/db",
        "E2E_REDIS_URL": "redis://:" + "canary-redis-6a7b8c" + "@127.0.0.1:2/0",
        "E2E_FAKE_LLM_URL": "http://127.0.0.1:28200",
        "E2E_FAKE_LLM_CONTROL_TOKEN": "-".join(["canary", "model", "b2c3d4"]),
        "E2E_SIM_URL": "http://127.0.0.1:28100",
        "E2E_SIM_CONTROL_TOKEN": "-".join(["canary", "sim", "9d0e1f"]),
        "E2E_AMQP_URL": "amqp://drone:" + "canary-amqp-2c3d4e" + "@127.0.0.1:3/%2F",
    }
    return env | overrides


def test_settings_come_from_the_environment() -> None:
    settings = Settings.from_env(_env())

    assert settings.api_url == "http://127.0.0.1:28000"
    assert settings.admin_password.reveal() == "canary-admin-0a1b2c"
    assert settings.timeouts == Timeouts()


def test_every_missing_variable_is_named_at_once() -> None:
    with pytest.raises(SettingsError) as raised:
        Settings.from_env({})

    assert all(name in str(raised.value) for name in REQUIRED)
    assert "make e2e" in str(raised.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("E2E_API_URL", "ftp://127.0.0.1"),
        ("E2E_WEB_URL", "127.0.0.1:28080"),
        ("E2E_SIM_URL", "http://user:canary-url-pw@127.0.0.1"),
        ("E2E_TIMEOUT_MULTIPLIER", "0"),
        ("E2E_TIMEOUT_MULTIPLIER", "-2"),
        ("E2E_TIMEOUT_MULTIPLIER", "nan"),
        ("E2E_TIMEOUT_MULTIPLIER", "fast"),
    ],
)
def test_a_bad_value_is_refused_by_name_without_echoing_it(name: str, value: str) -> None:
    with pytest.raises(SettingsError, match=name) as raised:
        Settings.from_env(_env(**{name: value}))

    assert "canary" not in str(raised.value)


def test_no_secret_appears_in_a_repr() -> None:
    settings = Settings.from_env(_env())

    assert "canary" not in repr(settings)
    assert "canary" not in str(dataclasses.astuple(settings))


def test_secret_values_include_the_passwords_inside_the_urls() -> None:
    values = Settings.from_env(_env()).secret_values()

    passwords = {"canary-db-3d4e5f", "canary-redis-6a7b8c", "canary-amqp-2c3d4e"}
    assert passwords | {"canary-sim-9d0e1f"} <= set(values)


def test_the_default_timeouts() -> None:
    assert dataclasses.asdict(Timeouts()) == {
        "ui_expect": 10,
        "http": 10,
        "event": 10,
        "poll": 10,
        "slow_operation": 30,
        "test": 90,
    }


def test_one_multiplier_scales_every_timeout() -> None:
    scaled = Settings.from_env(_env(E2E_TIMEOUT_MULTIPLIER="1.5")).timeouts

    assert dataclasses.astuple(scaled) == tuple(
        seconds * 1.5 for seconds in dataclasses.astuple(Timeouts())
    )
