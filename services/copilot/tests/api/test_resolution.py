"""Names to things: a place must be in the catalog and a drone in the caller's running sandbox,
whether the rules or the model chose it."""

import pytest

from .conftest import Copilot, actions

pytestmark = pytest.mark.integration

CATALOG = "I can only fly to these places"


def test_the_rules_turn_a_named_place_into_a_proposal_and_change_nothing(
    copilot: Copilot,
) -> None:
    visitor = copilot.visitor()

    reply = copilot.as_(visitor).say("Send drone 1 to Azrieli")

    assert reply["steps"][0]["operation"] == "create_and_start_mission"
    assert {seen.method for seen in visitor.requests} == {"GET"}


def test_the_rules_offer_the_catalog_for_an_unknown_place(copilot: Copilot) -> None:
    reply = copilot.as_(copilot.visitor()).say("Send drone 1 to Jaffa")

    assert reply["text"].startswith(CATALOG)


@pytest.mark.parametrize("drone", ["another sandbox's", "a missing one"])
def test_the_model_cannot_choose_a_drone_outside_the_running_sandbox(
    copilot: Copilot, drone: str
) -> None:
    visitor = copilot.visitor()
    chosen = "sbbbbbbbbbbb-d001" if drone == "another sandbox's" else f"{visitor.namespace}-d009"
    copilot.model.script("Land it", actions({"type": "land", "drone_id": chosen}))

    reply = copilot.as_(visitor).say("Land it", adult_notice_accepted=True)

    assert reply["text"] == "Choose a drone in your running sandbox."


@pytest.mark.parametrize("kind", ["fly_to", "plan_mission"])
def test_the_model_must_choose_places_from_the_catalog(copilot: Copilot, kind: str) -> None:
    visitor = copilot.visitor()
    action: dict[str, object] = (
        {"type": "fly_to", "drone_id": visitor.own, "place_id": "jaffa"}
        if kind == "fly_to"
        else {
            "type": "plan_mission",
            "drone_id": visitor.own,
            "place_ids": ["azrieli-towers", "jaffa"],
        }
    )
    copilot.model.script("Fly there", actions(action))

    reply = copilot.as_(visitor).say("Fly there", adult_notice_accepted=True)

    assert reply["text"].startswith(CATALOG)
