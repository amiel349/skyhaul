"""Where the stack is and how to sign in, from environment variables only.

Nothing has a secret default. ``make e2e`` fills the variables from the E2E stack's generated
``.env.e2e`` (tools/e2e_stack.py). The object is built once per session and injected; nothing
imports it as a global.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import unquote, urlsplit

from tests.infra.artifacts.redaction import Secret
from tests.infra.timeouts import Timeouts

REQUIRED: Final = (
    "E2E_API_URL",
    "E2E_WEB_URL",
    "E2E_ADMIN_EMAIL",
    "E2E_ADMIN_PASSWORD",
    "E2E_DATABASE_URL",
    "E2E_REDIS_URL",
    "E2E_SIM_URL",
    "E2E_SIM_CONTROL_TOKEN",
    "E2E_FAKE_LLM_URL",
    "E2E_FAKE_LLM_CONTROL_TOKEN",
    "E2E_AMQP_URL",
)


class SettingsError(Exception):
    """Names the variables that are wrong. Never holds a value."""


@dataclass(frozen=True)
class Settings:
    api_url: str
    web_url: str
    """The web UI. It proxies the API, so the browser sees one origin."""
    sim_url: str
    fake_llm_url: str
    admin_email: str
    admin_password: Secret = field(repr=False)
    database_url: Secret = field(repr=False)
    redis_url: Secret = field(repr=False)
    sim_control_token: Secret = field(repr=False)
    fake_llm_control_token: Secret = field(repr=False)
    broker_url: Secret = field(repr=False)
    """The broker user of the fake drones: it can hear commands and send telemetry, and
    cannot send a command."""
    timeouts: Timeouts = field(default_factory=Timeouts)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        missing = [name for name in REQUIRED if not env.get(name, "").strip()]
        if missing:
            raise SettingsError(
                f"missing environment variables: {', '.join(missing)}. Run the suite with "
                "'make e2e' (after 'make e2e-up'), which sets them."
            )
        try:
            timeouts = Timeouts.from_env(env)
        except ValueError as exc:
            raise SettingsError(str(exc)) from None
        return cls(
            api_url=_http_url(env, "E2E_API_URL"),
            web_url=_http_url(env, "E2E_WEB_URL"),
            sim_url=_http_url(env, "E2E_SIM_URL"),
            fake_llm_url=_http_url(env, "E2E_FAKE_LLM_URL"),
            admin_email=env["E2E_ADMIN_EMAIL"].strip(),
            admin_password=Secret(env["E2E_ADMIN_PASSWORD"]),
            database_url=Secret(env["E2E_DATABASE_URL"]),
            redis_url=Secret(env["E2E_REDIS_URL"]),
            sim_control_token=Secret(env["E2E_SIM_CONTROL_TOKEN"]),
            fake_llm_control_token=Secret(env["E2E_FAKE_LLM_CONTROL_TOKEN"]),
            broker_url=Secret(env["E2E_AMQP_URL"]),
            timeouts=timeouts,
        )

    def secret_values(self) -> tuple[str, ...]:
        """Everything the redactor must remove, including the passwords inside the URLs."""
        secret_urls = (self.database_url, self.redis_url, self.broker_url)
        urls = tuple(url.reveal() for url in secret_urls)
        passwords = [urlsplit(url).password or "" for url in urls]
        return (
            self.admin_password.reveal(),
            self.sim_control_token.reveal(),
            self.fake_llm_control_token.reveal(),
            *urls,
            *passwords,
            *(unquote(password) for password in passwords),
        )


def _http_url(env: Mapping[str, str], name: str) -> str:
    value = env[name].strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise SettingsError(f"{name} must be an http(s) URL without credentials")
    return value
