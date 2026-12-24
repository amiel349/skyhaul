"""The conversation copilot remembers for the model (ADR 0025), read from the history the next
model call carries, and new chat, which forgets it. The stored row's TTL stays in
test_redis_acl.py."""

from collections.abc import Callable
from http import HTTPStatus

import pytest

from .conftest import Copilot, Options, actions, answer, failure

pytestmark = pytest.mark.integration

BUSY = "SkyhaulAI is busy, using simple mode."
CLARIFY = {"type": "clarify", "question": "Which museum?", "choices": ["Palmach Museum", "Muza"]}


def _turn(user: str, reply: str, proposed: list[dict[str, object]] | None = None) -> list[object]:
    """One remembered turn as the model gets it: the user's step, then the model's."""
    return [{"message": user}, {"reply": reply, "proposed": proposed or []}]


def test_the_next_message_carries_the_earlier_turn(copilot: Copilot) -> None:
    client = copilot.as_(copilot.visitor())
    copilot.model.script("Is it landed?", answer("The drone is landed."))
    copilot.model.script("And now?", answer("Still landed."))
    client.say("Is it landed?", adult_notice_accepted=True)

    client.say("And now?", adult_notice_accepted=True)

    assert copilot.model.history("And now?") == _turn("Is it landed?", "The drone is landed.")


def test_memory_keeps_only_the_types_and_ids_of_a_proposal(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    fly = {"type": "fly_to", "drone_id": visitor.own, "place_id": "azrieli-towers"}
    copilot.model.script("Send it to Azrieli", actions(fly))
    copilot.model.script("Now send it home", answer("OK."))
    copilot.as_(visitor).say("Send it to Azrieli", adult_notice_accepted=True)

    copilot.as_(visitor).say("Now send it home", adult_notice_accepted=True)

    (user, model) = copilot.model.history("Now send it home")
    assert user == {"message": "Send it to Azrieli"}
    assert set(model) == {"reply", "proposed"}
    assert model["proposed"] == [fly]


def test_memory_keeps_the_six_latest_turns(copilot_with: Callable[[Options], Copilot]) -> None:
    copilot = copilot_with(Options(visitor_limits=(20, 100)))
    client = copilot.as_(copilot.visitor())
    for index in range(1, 8):
        copilot.model.script(f"Message {index}", answer(f"Reply {index}"))
        client.say(f"Message {index}", adult_notice_accepted=True)
    copilot.model.script("Which ones?", answer("These."))

    client.say("Which ones?", adult_notice_accepted=True)

    users = [step["message"] for step in copilot.model.history("Which ones?")[::2]]
    assert users == [f"Message {index}" for index in range(2, 8)]


def test_a_message_that_may_not_go_to_the_model_is_not_remembered(copilot: Copilot) -> None:
    client = copilot.as_(copilot.visitor())
    client.say("private rules-only text")
    copilot.model.script("Is it landed?", answer("Yes."))

    client.say("Is it landed?", adult_notice_accepted=True)

    assert copilot.model.history("Is it landed?") == []


def test_another_user_does_not_get_the_owners_history(copilot: Copilot) -> None:
    owner = copilot.visitor()
    other = copilot.visitor(namespace=owner.namespace, drones=list(owner.drones))
    copilot.model.script("Is it landed?", answer("Yes."))
    copilot.model.script("And now?", answer("Still."))
    copilot.as_(owner).say("Is it landed?", adult_notice_accepted=True)

    copilot.as_(other).say("And now?", adult_notice_accepted=True)

    assert copilot.model.history("And now?") == []


def test_new_chat_forgets_the_turns(copilot: Copilot) -> None:
    client = copilot.as_(copilot.visitor())
    copilot.model.script("Is it landed?", answer("Yes."))
    copilot.model.script("And now?", answer("Still."))
    client.say("Is it landed?", adult_notice_accepted=True)

    client.new_chat()
    client.say("And now?", adult_notice_accepted=True)

    assert copilot.model.history("And now?") == []


def test_new_chat_can_be_repeated(copilot: Copilot) -> None:
    client = copilot.as_(copilot.visitor())
    client.new_chat()

    client.new_chat()


def test_new_chat_needs_a_signed_in_owner(copilot: Copilot) -> None:
    assert copilot.anonymous().ask_for_new_chat().status == HTTPStatus.UNAUTHORIZED


def test_new_chat_needs_a_running_sandbox_and_then_forgets_nothing(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    copilot.model.script("Is it landed?", answer("Yes."))
    copilot.model.script("And now?", answer("Still."))
    copilot.as_(visitor).say("Is it landed?", adult_notice_accepted=True)
    visitor.sandbox_state = "STOPPED"

    refusal = copilot.as_(visitor).ask_for_new_chat()
    visitor.sandbox_state = "RUNNING"
    copilot.as_(visitor).say("And now?", adult_notice_accepted=True)

    assert (refusal.status, refusal.error) == (HTTPStatus.FORBIDDEN, "sandbox_required")
    assert copilot.model.history("And now?") == _turn("Is it landed?", "Yes.")


def test_without_redis_new_chat_is_refused(copilot_without_redis: Copilot) -> None:
    copilot = copilot_without_redis

    answer_ = copilot.as_(copilot.visitor()).ask_for_new_chat()

    assert (answer_.status, answer_.error) == (HTTPStatus.SERVICE_UNAVAILABLE, "chat_unavailable")


def test_a_busy_fallback_proposal_is_remembered_with_its_actions(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    copilot.model.script("Send drone 1 to Azrieli", failure(HTTPStatus.TOO_MANY_REQUESTS))
    copilot.model.script("Same for drone 2", answer("OK."))
    copilot.as_(visitor).say("Send drone 1 to Azrieli", adult_notice_accepted=True)

    copilot.as_(visitor).say("Same for drone 2", adult_notice_accepted=True)

    (_, model) = copilot.model.history("Same for drone 2")
    assert model["reply"].startswith(BUSY)
    assert model["proposed"] == [
        {"type": "fly_to", "drone_id": visitor.own, "place_id": "azrieli-towers"}
    ]


def test_a_question_back_comes_with_its_choices(copilot: Copilot) -> None:
    copilot.model.script("Fly drone 1 to the museum", actions(CLARIFY))

    reply = copilot.as_(copilot.visitor()).say(
        "Fly drone 1 to the museum", adult_notice_accepted=True
    )

    assert reply == {
        "kind": "text",
        "text": "Which museum?",
        "clarify": {"question": "Which museum?", "choices": ["Palmach Museum", "Muza"]},
    }


def test_a_clicked_choice_reaches_the_model_with_the_question_it_answers(
    copilot: Copilot,
) -> None:
    client = copilot.as_(copilot.visitor())
    copilot.model.script("Fly drone 1 to the museum", actions(CLARIFY))
    copilot.model.script("Palmach Museum", answer("OK."))
    client.say("Fly drone 1 to the museum", adult_notice_accepted=True)

    client.say("Palmach Museum", adult_notice_accepted=True)

    (_, model) = copilot.model.history("Palmach Museum")
    assert model["reply"] == "Choices: Palmach Museum | Muza\nWhich museum?"


def test_a_long_answer_beside_a_question_cannot_push_its_choices_out_of_memory(
    copilot: Copilot,
) -> None:
    client = copilot.as_(copilot.visitor())
    choices = [f"{n} " + "c" * 78 for n in range(1, 5)]
    question = {"type": "clarify", "question": "q" * 300, "choices": choices}
    copilot.model.script(
        "Fly drone 1 somewhere nice", actions({"type": "answer", "text": "a" * 1000}, question)
    )
    copilot.model.script(choices[2], answer("OK."))
    client.say("Fly drone 1 somewhere nice", adult_notice_accepted=True)

    client.say(choices[2], adult_notice_accepted=True)

    (_, model) = copilot.model.history(choices[2])
    assert model["reply"].startswith("Choices: " + " | ".join(choices) + "\nq")
