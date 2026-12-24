"""The budgets in front of the model: the visitor's own limit, refused with Retry-After, and
the global model budget, which every attempt is charged to before it is sent (ADR 0025). Each
limit is reached by using it up. The minute and day windows stay in test_redis_acl.py."""

import json
from collections.abc import Callable
from http import HTTPStatus

import pytest

from tests.client.refusal import refused

from .conftest import HANG, Copilot, Options, answer

pytestmark = pytest.mark.integration

BUSY = "SkyhaulAI is busy, using simple mode."
COUNT = "How many drones?"
COUNTED = "Drones in your sandbox: 1."


def test_the_global_model_limit_uses_the_rules(
    copilot_with: Callable[[Options], Copilot],
) -> None:
    copilot = copilot_with(Options(gemini_limits=(1, 300)))
    copilot.model.script("Is it landed?", answer("Yes."))
    copilot.as_(copilot.visitor()).say("Is it landed?", adult_notice_accepted=True)

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == f"{BUSY}\n{COUNTED}"
    assert copilot.model.calls(COUNT) == []


def test_the_visitor_limit_says_when_to_retry(copilot_with: Callable[[Options], Copilot]) -> None:
    copilot = copilot_with(Options(visitor_limits=(1, 30)))
    visitor = copilot.visitor()
    copilot.as_(visitor).say(COUNT)

    with refused(HTTPStatus.TOO_MANY_REQUESTS, "chat_limit_reached") as refusal:
        copilot.as_(visitor).say(COUNT)

    assert 1 <= int(refusal.value.headers["retry-after"]) <= 60


def test_another_visitor_is_not_held_to_the_first_ones_limit(
    copilot_with: Callable[[Options], Copilot],
) -> None:
    copilot = copilot_with(Options(visitor_limits=(1, 30)))
    copilot.as_(copilot.visitor()).say(COUNT)

    assert copilot.as_(copilot.visitor()).say(COUNT)["text"] == COUNTED


def test_a_failed_model_call_still_uses_up_the_global_budget(
    copilot_with: Callable[[Options], Copilot],
) -> None:
    copilot = copilot_with(Options(gemini_limits=(2, 300)))
    copilot.model.script("Is it landed?", HANG, HANG)
    copilot.as_(copilot.visitor()).say("Is it landed?", adult_notice_accepted=True)
    copilot.model.script(COUNT, answer("Two of them."))

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == f"{BUSY}\n{COUNTED}"
    assert copilot.model.calls(COUNT) == []


def test_an_alert_outage_uses_the_rules_without_charging_the_model(
    copilot_with: Callable[[Options], Copilot],
) -> None:
    copilot = copilot_with(Options(gemini_limits=(1, 300)))
    visitor = copilot.visitor()
    visitor.override("alerts", HTTPStatus.SERVICE_UNAVAILABLE)

    reply = copilot.as_(visitor).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == f"{BUSY}\n{COUNTED}"
    assert copilot.model.calls(COUNT) == []
    visitor.overrides.clear()
    copilot.model.script("Is it landed?", answer("The drone is landed."))
    later = copilot.as_(visitor).say("Is it landed?", adult_notice_accepted=True)
    assert later["text"] == "The drone is landed."


def test_without_redis_a_message_is_refused(copilot_without_redis: Copilot) -> None:
    copilot = copilot_without_redis

    answer_ = copilot.as_(copilot.visitor()).ask(COUNT)

    assert (answer_.status, answer_.error) == (HTTPStatus.SERVICE_UNAVAILABLE, "chat_unavailable")


@pytest.mark.parametrize(
    "content",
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
    ids=[
        "empty",
        "blank",
        "number",
        "duplicate key",
        "consent as text",
        "unknown field",
        "lone surrogate",
        "501 characters",
        "over 16 KiB",
    ],
)
def test_an_invalid_message_is_refused(copilot: Copilot, content: bytes) -> None:
    answer_ = copilot.as_(copilot.visitor()).send_raw(content)

    assert (answer_.status, answer_.error) == (HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_message")
