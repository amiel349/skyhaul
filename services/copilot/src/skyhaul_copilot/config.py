"""Every setting the copilot starts with, in one object: read from the environment in
production, passed to ``create_app`` by a test that serves the app."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from skyhaul_copilot.budgets import VISITOR_LIMITS
from skyhaul_copilot.edge import Edge
from skyhaul_copilot.gemini import GeminiConfig
from skyhaul_copilot.messages import MessageConfig

REDIS_PORT = 6379


@dataclass(frozen=True)
class CopilotConfig:
    fleet_url: str
    """The fleet API's base URL, ending in ``/api/v1/``."""
    redis_password: str = field(repr=False)
    """The password of Redis's ``copilot`` user."""
    redis_host: str = "redis"
    redis_port: int = REDIS_PORT
    gemini: GeminiConfig | None = None
    """None: no model key, so every message goes to the rules parser."""
    messages: MessageConfig = field(default_factory=MessageConfig)
    edge: Edge = field(default_factory=Edge)
    visitor_limits: tuple[int, int] = VISITOR_LIMITS
    """Messages per visitor in a rolling minute and a Pacific day."""

    def __post_init__(self) -> None:
        if not self.redis_password:
            raise ValueError("COPILOT_REDIS_PASSWORD is required")
        if not all(limit >= 1 for limit in self.visitor_limits):
            raise ValueError("Copilot visitor limits must be at least 1")
        # Behind the edge an unknown country is a request nginx did not vouch for: it must
        # never be given Gemini, so the dev and E2E switch that allows it cannot be on here.
        if self.edge.token is not None and self.messages.allow_unknown_country:
            raise ValueError("COPILOT_ALLOW_UNKNOWN_COUNTRY must be off with TRUSTED_EDGE set")

    @classmethod
    def from_env(cls) -> CopilotConfig:
        return cls(
            fleet_url=os.environ["FLEET_API_URL"],
            redis_password=os.environ["COPILOT_REDIS_PASSWORD"],
            redis_host=os.environ["REDIS_HOST"],
            redis_port=int(os.getenv("REDIS_PORT", str(REDIS_PORT))),
            gemini=GeminiConfig.from_env(),
            messages=MessageConfig.from_env(),
            edge=Edge.from_env(),
        )
