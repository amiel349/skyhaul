"""Handle one chat message, with the remembered turns, without performing fleet writes."""

import logging
import math
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import httpx
from skyhaul_contracts.eta import Point

from skyhaul_copilot.access import ChatError, Owner
from skyhaul_copilot.budgets import GEMINI_LIMITS, ChatBudgets
from skyhaul_copilot.context import model_context
from skyhaul_copilot.edge import gemini_allowed
from skyhaul_copilot.gemini import RETRYABLE, ProviderError
from skyhaul_copilot.memory import Conversations, Turn, summary
from skyhaul_copilot.places import MAP_PIN, PLACE_CHOICES, PLACES, in_demo_area
from skyhaul_copilot.proposals import Proposals
from skyhaul_copilot.rules import parse_rules
from skyhaul_copilot.snapshot import Snapshot, load_snapshot, with_missions, with_recent_alerts
from skyhaul_copilot.steps import ConflictingIntents, PlanUnavailable, UnknownMission, plan

EXAMPLE = "Try: Send drone 1 to Azrieli Towers."
MISUNDERSTOOD = "I didn't understand. " + EXAMPLE
# The web ChatPanel recognizes the two exact simple-mode no-match replies for its Fleet link.
RULES_ONLY = "Chat understands simple commands only right now. " + EXAMPLE
BUSY = "SkyhaulAI is busy, using simple mode."
INVALID = "Enter a message of 1 to 500 characters."
OUTSIDE = "Pick a point inside the demo area."
NO_PIN = "Pick a point with Pick on map first, then ask again."
log = logging.getLogger(__name__)


class Provider(Protocol):
    def parse(
        self,
        message: str,
        context: dict[str, object],
        *,
        history: Sequence[Turn] = (),
        request_id: str | None = None,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class GeminiResult:
    """The model's document, or None, and one failure code per failed attempt."""

    output: dict[str, Any] | None
    failures: tuple[str, ...] = ()


def ask_gemini(
    gemini: Provider,
    message: str,
    context: dict[str, object],
    *,
    history: Sequence[Turn],
    reserve: Callable[[], bool],
    request_id: str | None = None,
) -> GeminiResult:
    """At most two attempts, each with its own budget slot. Retry only when the first call
    got no answer (timeout, no connection, 5xx); a 429, an incomplete answer or invalid
    output would not change on a second call (ADR 0025)."""
    failures: list[str] = []
    for attempt in (1, 2):
        if not reserve():
            break
        try:
            output = gemini.parse(message, context, history=history, request_id=request_id)
        except ProviderError as error:
            code = str(error)
            failures.append(code)
            log.info("gemini request_id=%s attempt=%d code=%s", request_id, attempt, code)
            if code not in RETRYABLE:
                break
        else:
            return GeminiResult(output, tuple(failures))
    return GeminiResult(None, tuple(failures))


def _coordinate(value: object) -> float | None:
    """A JSON number as a finite float. A boolean is not a number here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # an integer with hundreds of digits
        return None
    return number if math.isfinite(number) else None


def map_point(value: object) -> Point:
    """The clicked point: exactly lat and lon, finite numbers, inside the demo area. Rounded to
    six decimals (about 0.1 m), so the card, the stored proposal and the waypoint agree."""
    if not isinstance(value, dict) or value.keys() != {"lat", "lon"}:
        raise ChatError(422, "invalid_message", OUTSIDE)
    lat, lon = _coordinate(value["lat"]), _coordinate(value["lon"])
    if lat is None or lon is None or not in_demo_area(Point(lat, lon)):
        raise ChatError(422, "invalid_message", OUTSIDE)
    return Point(round(lat, 6), round(lon, 6))


@dataclass(frozen=True)
class Message:
    text: str
    adult_notice_accepted: bool
    # Only ever from the request body, checked here: never from a header or from memory.
    map_point: Point | None = None

    @classmethod
    def from_json(cls, data: object) -> "Message":
        if (
            not isinstance(data, dict)
            or data.keys() - {"text", "adult_notice_accepted", "map_point"}
            or not isinstance(text := data.get("text"), str)
            or len(text) > 500
            or not text.strip()
            or any(0xD800 <= ord(char) <= 0xDFFF for char in text)
            or type(accepted := data.get("adult_notice_accepted", False)) is not bool
        ):
            raise ChatError(422, "invalid_message", INVALID)
        point = map_point(data["map_point"]) if "map_point" in data else None
        return cls(text, accepted, point)


@dataclass(frozen=True)
class MessageConfig:
    allow_unknown_country: bool = False
    gemini_limits: tuple[int, int] = GEMINI_LIMITS
    # None: every country gemini_allowed() accepts. A set narrows Gemini to those countries;
    # visitors elsewhere get the rules parser (the owner limited the demo to IL, 2026-12-14).
    gemini_countries: frozenset[str] | None = None

    def __post_init__(self) -> None:
        # Checked here, not only in from_env, so a config passed to create_app is held to it too.
        if any(
            not 0 <= limit <= maximum
            for limit, maximum in zip(self.gemini_limits, GEMINI_LIMITS, strict=True)
        ):
            raise ValueError("Copilot Gemini limits must be within the verified budget")
        if not all(gemini_allowed(code) for code in self.gemini_countries or ()):
            raise ValueError("COPILOT_GEMINI_COUNTRIES may list only countries Gemini may serve")

    @classmethod
    def from_env(cls) -> "MessageConfig":
        limits = (
            int(os.getenv("COPILOT_GEMINI_RPM", str(GEMINI_LIMITS[0]))),
            int(os.getenv("COPILOT_GEMINI_RPD", str(GEMINI_LIMITS[1]))),
        )
        listed = os.getenv("COPILOT_GEMINI_COUNTRIES", "").replace(",", " ").split()
        return cls(
            allow_unknown_country=os.getenv("COPILOT_ALLOW_UNKNOWN_COUNTRY", "").strip().lower()
            == "true",
            gemini_limits=limits,
            gemini_countries=frozenset(listed) or None,
        )


@dataclass(frozen=True)
class MessageReply:
    text: str
    provider: str
    code: str
    proposal: dict[str, Any] | None = None
    # The checked actions behind a proposal, remembered as types and IDs.
    intents: list[dict[str, Any]] = field(default_factory=list)
    # One question with 2 to 4 choices, shown as buttons. text carries the question too.
    clarify: dict[str, Any] | None = None

    def body(self) -> dict[str, Any]:
        extra = {"clarify": self.clarify} if self.clarify else {}
        return {"kind": "text", **(self.proposal or {}), "text": self.text, **extra}

    def remembered(self) -> str:
        """What memory keeps of the reply. For a question, the choices come first and then the
        question: memory cuts a reply at 500 characters, and four choices take at most 341, so
        a clicked choice always reaches the model with the options it answered."""
        if not self.clarify:
            return self.text
        question = self.clarify["question"]
        answers = self.text.removesuffix(question).rstrip("\n")
        choices = "Choices: " + " | ".join(self.clarify["choices"])
        return "\n".join(part for part in (choices, question, answers) if part)


NOT_INTENTS = ("answer", "clarify")
NO_DRONE = ("answer", "clarify", "start_mission", "abort_mission")


def action_scope_error(actions: list[dict[str, Any]], snapshot: Snapshot) -> str | None:
    """Reject the entire action document when a drone or place is outside scope. A mission
    action names no drone: planning checks that its mission belongs to this sandbox. map-pin
    is a place only in a message that carries a checked map point (ADR 0025)."""
    ids = {drone.id for drone in snapshot.drones}
    for action in actions:
        if action["type"] in NO_DRONE:
            continue
        if action["drone_id"] not in ids:
            return "unknown_drone"
        places: tuple[str, ...] = ()
        if action["type"] == "fly_to":
            places = (action["place_id"],)
        elif action["type"] == "plan_mission":
            places = tuple(action["place_ids"])
        if MAP_PIN in places and snapshot.map_pin is None:
            return "missing_map_point"
        if any(place not in PLACES and place != MAP_PIN for place in places):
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
    if scope_error == "missing_map_point":
        return MessageReply(NO_PIN, provider, scope_error)
    answers = [action["text"] for action in actions if action["type"] == "answer"]
    intents = [action for action in actions if action["type"] not in NOT_INTENTS]
    if clarify := next((action for action in actions if action["type"] == "clarify"), None):
        # The provider lets a clarify through only with answers next to it (ADR 0025).
        question = {"question": clarify["question"], "choices": list(clarify["choices"])}
        text = "\n".join([*answers, clarify["question"]])
        return MessageReply(text, provider, "clarify", clarify=question)
    if not intents:
        return MessageReply("\n".join(answers), provider, "answer")
    try:
        steps = plan(fleet, snapshot, intents)
    except UnknownMission:
        return MessageReply(
            "Choose a mission of your running sandbox.", provider, "unknown_mission"
        )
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
        proposals.create(owner, intents, steps, snapshot.map_pin),
        intents,
    )


def _gemini_reply(
    message: Message,
    snapshot: Snapshot,
    *,
    fleet: httpx.Client,
    owner: Owner,
    budgets: ChatBudgets,
    proposals: Proposals,
    gemini: Provider,
    history: Sequence[Turn],
    request_id: str,
) -> MessageReply | None:
    """The model's reply, or None when chat must fall back to the rules."""
    try:
        context = model_context(with_missions(fleet, with_recent_alerts(fleet, snapshot)))
    except ChatError as error:
        if error.status != 503:
            raise
        log.info("gemini request_id=%s code=context_unavailable", request_id)
        return None
    result = ask_gemini(
        gemini,
        message.text,
        context,
        history=history,
        reserve=budgets.gemini,
        request_id=request_id,
    )
    if result.output is not None:
        return _checked_reply(result.output["actions"], snapshot, "gemini", fleet, owner, proposals)
    if result.failures[-1:] == ("invalid_output",):
        return MessageReply(MISUNDERSTOOD, "gemini", "invalid_output")
    if not result.failures:
        log.info("gemini request_id=%s code=budget_spent", request_id)
    return None


def _rules_reply(
    message: Message,
    snapshot: Snapshot,
    *,
    fleet: httpx.Client,
    owner: Owner,
    proposals: Proposals,
    busy: bool,
) -> MessageReply:
    actions = parse_rules(message.text, snapshot)
    if actions:
        reply = _checked_reply(actions, snapshot, "rules", fleet, owner, proposals)
    else:
        reply = MessageReply(RULES_ONLY, "rules", "no_match")
    if not busy:
        return reply
    # An eligible message that could not reach Gemini says why the reply is simpler.
    text = f"{BUSY} {EXAMPLE}" if reply.code == "no_match" else f"{BUSY}\n{reply.text}"
    # Keep the intents: memory stores what a fallback proposal proposed (ADR 0025).
    return replace(reply, text=text)


def reply_to_message(
    message: Message,
    *,
    fleet: httpx.Client,
    owner: Owner,
    budgets: ChatBudgets,
    proposals: Proposals,
    conversations: Conversations,
    config: MessageConfig,
    gemini: Provider | None,
    request_id: str,
    country: str | None = None,
) -> MessageReply:
    """``country`` is the one the trusted edge vouches for (ADR 0027), None when unknown."""
    if retry_after := budgets.visitor(owner.user_id):
        raise ChatError(429, "chat_limit_reached", "Chat limit reached.", retry_after=retry_after)
    # A known country decides by Google's regions; an unknown one only where dev or E2E allow it.
    region_ok = (
        gemini_allowed(country)
        and (config.gemini_countries is None or country in config.gemini_countries)
        if country
        else config.allow_unknown_country
    )
    eligible = (
        region_ok
        and message.adult_notice_accepted
        and gemini is not None
        and all(config.gemini_limits)
    )
    snapshot = replace(load_snapshot(fleet, owner), map_pin=message.map_point)
    if not eligible or gemini is None:
        # Only Gemini reads history, and only eligible messages are remembered (ADR 0025).
        return _rules_reply(
            message, snapshot, fleet=fleet, owner=owner, proposals=proposals, busy=False
        )
    reply = _gemini_reply(
        message,
        snapshot,
        fleet=fleet,
        owner=owner,
        budgets=budgets,
        proposals=proposals,
        gemini=gemini,
        history=conversations.history(owner),
        request_id=request_id,
    ) or _rules_reply(message, snapshot, fleet=fleet, owner=owner, proposals=proposals, busy=True)
    proposed = summary(reply.intents) if reply.proposal else ()
    conversations.remember(owner, Turn(message.text, reply.remembered(), proposed))
    return reply
