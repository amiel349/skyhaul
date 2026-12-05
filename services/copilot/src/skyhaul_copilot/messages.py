"""Handle one independent chat message without performing fleet writes."""

import logging
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from skyhaul_copilot.access import ChatError, Owner
from skyhaul_copilot.budgets import GEMINI_LIMITS, ChatBudgets
from skyhaul_copilot.gemini import ProviderError
from skyhaul_copilot.places import PLACE_CHOICES, PLACES
from skyhaul_copilot.proposals import Proposals
from skyhaul_copilot.rules import parse_rules
from skyhaul_copilot.snapshot import Snapshot, load_snapshot, with_recent_alerts
from skyhaul_copilot.steps import ConflictingIntents, PlanUnavailable, plan

EXAMPLE = "Try: Send drone 1 to Azrieli Towers."
MISUNDERSTOOD = "I didn't understand. " + EXAMPLE
RULES_ONLY = "Chat understands simple commands only right now. " + EXAMPLE
log = logging.getLogger(__name__)


class Provider(Protocol):
    def parse(
        self, message: str, context: dict[str, object], *, request_id: str | None = None
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Message:
    text: str
    adult_notice_accepted: bool

    @classmethod
    def from_json(cls, data: object) -> "Message":
        if (
            not isinstance(data, dict)
            or data.keys() - {"text", "adult_notice_accepted"}
            or not isinstance(text := data.get("text"), str)
            or len(text) > 500
            or not text.strip()
            or any(0xD800 <= ord(char) <= 0xDFFF for char in text)
            or type(accepted := data.get("adult_notice_accepted", False)) is not bool
        ):
            raise ChatError(422, "invalid_message", "Enter a message of 1 to 500 characters.")
        return cls(text, accepted)


@dataclass(frozen=True)
class MessageConfig:
    allow_unknown_country: bool = False
    gemini_limits: tuple[int, int] = GEMINI_LIMITS

    @classmethod
    def from_env(cls) -> "MessageConfig":
        limits = (
            int(os.getenv("COPILOT_GEMINI_RPM", str(GEMINI_LIMITS[0]))),
            int(os.getenv("COPILOT_GEMINI_RPD", str(GEMINI_LIMITS[1]))),
        )
        if any(
            not 0 <= limit <= maximum for limit, maximum in zip(limits, GEMINI_LIMITS, strict=True)
        ):
            raise ValueError("Copilot Gemini limits must be within the verified budget")
        return cls(
            allow_unknown_country=os.getenv("COPILOT_ALLOW_UNKNOWN_COUNTRY", "").strip().lower()
            == "true",
            gemini_limits=limits,
        )


@dataclass(frozen=True)
class MessageReply:
    text: str
    provider: str
    code: str
    proposal: dict[str, Any] | None = None

    def body(self) -> dict[str, Any]:
        return {"kind": "text", **(self.proposal or {}), "text": self.text}


def action_scope_error(actions: list[dict[str, Any]], snapshot: Snapshot) -> str | None:
    """Reject the entire action document when a drone or place is outside scope."""
    ids = {drone.id for drone in snapshot.drones}
    for action in actions:
        if action["type"] == "answer":
            continue
        if action["drone_id"] not in ids:
            return "unknown_drone"
        places: tuple[str, ...] = ()
        if action["type"] == "fly_to":
            places = (action["place_id"],)
        elif action["type"] == "plan_mission":
            places = tuple(action["place_ids"])
        if any(place not in PLACES for place in places):
            return "unknown_place"
    return None


def _checked_reply(
    actions: list[dict[str, Any]],
    snapshot: Snapshot,
    provider: str,
    fleet: httpx.Client,
    owner: Owner,
    proposals: Proposals,
) -> MessageReply:
    scope_error = action_scope_error(actions, snapshot)
    if scope_error == "unknown_drone":
        return MessageReply("Choose a drone in your running sandbox.", provider, scope_error)
    if scope_error == "unknown_place":
        return MessageReply(PLACE_CHOICES, provider, scope_error)
    answers = [action["text"] for action in actions if action["type"] == "answer"]
    intents = [action for action in actions if action["type"] != "answer"]
    if not intents:
        return MessageReply("\n".join(answers), provider, "answer")
    try:
        steps = plan(fleet, snapshot, intents)
    except ConflictingIntents:
        return MessageReply(
            "Ask for one movement at a time for each drone.", provider, "conflicting_intents"
        )
    except PlanUnavailable:
        return MessageReply(
            "The drone isn't ready for that request. Please ask again.",
            provider,
            "plan_unavailable",
        )
    return MessageReply(
        "\n".join([*answers, "Review and confirm the proposed steps."]),
        provider,
        "proposal",
        proposals.create(owner, intents, steps),
    )


def reply_to_message(
    message: Message,
    *,
    fleet: httpx.Client,
    owner: Owner,
    budgets: ChatBudgets,
    proposals: Proposals,
    config: MessageConfig,
    gemini: Provider | None,
    request_id: str,
) -> MessageReply:
    if retry_after := budgets.visitor(owner.user_id):
        raise ChatError(429, "chat_limit_reached", "Chat limit reached.", retry_after=retry_after)
    # There is no trusted country input until M7. Browser/proxy country headers never opt in.
    eligible = (
        config.allow_unknown_country
        and message.adult_notice_accepted
        and gemini is not None
        and all(config.gemini_limits)
    )
    snapshot = load_snapshot(fleet, owner)
    if eligible and gemini is not None:
        try:
            context = with_recent_alerts(fleet, snapshot).model_data()
        except ChatError as error:
            if error.status != 503:
                raise
            log.info("gemini request_id=%s code=context_unavailable", request_id)
        else:
            if budgets.gemini():
                try:
                    parsed = gemini.parse(message.text, context, request_id=request_id)
                except ProviderError as error:
                    code = str(error)
                    log.info("gemini request_id=%s code=%s", request_id, code)
                    if code == "invalid_output":
                        return MessageReply(MISUNDERSTOOD, "gemini", "invalid_output")
                else:
                    return _checked_reply(
                        parsed["actions"], snapshot, "gemini", fleet, owner, proposals
                    )
    actions = parse_rules(message.text, snapshot)
    if actions:
        return _checked_reply(actions, snapshot, "rules", fleet, owner, proposals)
    return MessageReply(RULES_ONLY, "rules", "no_match")
