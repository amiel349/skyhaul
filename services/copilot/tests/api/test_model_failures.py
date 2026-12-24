"""When the model fails: one retry for a call that got no answer, then the rules with "busy";
the reason is logged, never the text. The scripted model fails as the real one does: it hangs,
answers 4xx or 5xx, or sends an incomplete or invalid document."""

import logging
from collections.abc import Callable
from http import HTTPStatus

import pytest

from .conftest import (
    HANG,
    INCOMPLETE,
    Copilot,
    Options,
    Reply,
    answer,
    closed_port,
    completed,
    failure,
)

pytestmark = pytest.mark.integration

BUSY = "SkyhaulAI is busy, using simple mode."
COUNT = "How many drones?"
COUNTED = "Drones in your sandbox: 1."
FAILURES: dict[str, tuple[Reply, ...]] = {
    "timeout": (HANG, HANG),
    "http_5xx": (
        failure(HTTPStatus.SERVICE_UNAVAILABLE),
        failure(HTTPStatus.INTERNAL_SERVER_ERROR),
    ),
    "http_4xx": (failure(HTTPStatus.BAD_REQUEST),),
    "rate_limited": (failure(HTTPStatus.TOO_MANY_REQUESTS),),
    "incomplete": (INCOMPLETE,),
}


@pytest.mark.parametrize("code", FAILURES)
def test_a_model_failure_uses_the_rules_and_says_chat_is_busy(copilot: Copilot, code: str) -> None:
    copilot.model.script(COUNT, *FAILURES[code])

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == f"{BUSY}\n{COUNTED}"


def test_an_unreachable_model_is_retried_once_then_the_rules_say_chat_is_busy(
    copilot_with: Callable[[Options], Copilot], caplog: pytest.LogCaptureFixture
) -> None:
    copilot = copilot_with(Options(model_url=f"http://127.0.0.1:{closed_port()}/v1"))

    with caplog.at_level(logging.INFO, logger="skyhaul_copilot"):
        reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == f"{BUSY}\n{COUNTED}"
    # A closed port cannot answer the retry, so the log shows it: two attempts, no third.
    assert "attempt=1 code=unavailable" in caplog.text
    assert "attempt=2 code=unavailable" in caplog.text
    assert "attempt=3" not in caplog.text


@pytest.mark.parametrize(
    "first", [HANG, failure(HTTPStatus.SERVICE_UNAVAILABLE)], ids=["timeout", "http_5xx"]
)
def test_a_call_with_no_answer_is_retried_once(copilot: Copilot, first: Reply) -> None:
    copilot.model.script("Is it landed?", first, answer("The drone is landed."))

    reply = copilot.as_(copilot.visitor()).say("Is it landed?", adult_notice_accepted=True)

    assert reply["text"] == "The drone is landed."
    assert len(copilot.model.calls("Is it landed?")) == 2


@pytest.mark.parametrize(
    "reply",
    [
        failure(HTTPStatus.TOO_MANY_REQUESTS),
        INCOMPLETE,
        completed("not a document"),
        failure(HTTPStatus.BAD_REQUEST),
    ],
    ids=["rate_limited", "incomplete", "invalid_output", "http_4xx"],
)
def test_a_call_that_got_an_answer_is_not_retried(copilot: Copilot, reply: Reply) -> None:
    copilot.model.script(COUNT, reply, answer("A retry would get this."))

    copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert len(copilot.model.calls(COUNT)) == 1


def test_the_retry_needs_a_global_slot(copilot_with: Callable[[Options], Copilot]) -> None:
    copilot = copilot_with(Options(gemini_limits=(1, 300)))
    copilot.model.script(COUNT, HANG, answer("A retry would get this."))

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert len(copilot.model.calls(COUNT)) == 1
    assert reply["text"].startswith(BUSY)


def test_each_failed_attempt_logs_its_reason(
    copilot: Copilot, caplog: pytest.LogCaptureFixture
) -> None:
    copilot.model.script(COUNT, HANG, failure(HTTPStatus.SERVICE_UNAVAILABLE))

    with caplog.at_level(logging.INFO, logger="skyhaul_copilot"):
        copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert "attempt=1 code=timeout" in caplog.text
    assert "attempt=2 code=http_5xx" in caplog.text


def test_the_rules_without_consent_do_not_say_busy(copilot: Copilot) -> None:
    reply = copilot.as_(copilot.visitor()).say("Send it back")

    assert reply["text"].startswith("Chat understands simple commands only right now.")


def test_an_invalid_document_does_not_fall_back_to_the_rules(copilot: Copilot) -> None:
    copilot.model.script(COUNT, completed('{"schema_version": 2, "actions": []}'))

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == "I didn't understand. Try: Send drone 1 to Azrieli Towers."


def test_a_model_refusal_is_shown_as_it_is(copilot: Copilot) -> None:
    copilot.model.script(COUNT, answer("I can't help with that."))

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply["text"] == "I can't help with that."


def test_the_message_log_never_holds_the_users_or_the_models_text(
    copilot: Copilot, caplog: pytest.LogCaptureFixture
) -> None:
    visitor = copilot.visitor()
    copilot.model.script("private message marker", answer("model text marker"))

    with caplog.at_level(logging.INFO, logger="skyhaul_copilot"):
        copilot.as_(visitor).say("private message marker", adult_notice_accepted=True)

    line = next(r.message for r in caplog.records if r.message.startswith("chat request_id="))
    assert ("provider=gemini" in line, "code=answer" in line) == (True, True)
    assert not any(
        marker in caplog.text
        for marker in ("private message marker", "model text marker", visitor.token)
    )
