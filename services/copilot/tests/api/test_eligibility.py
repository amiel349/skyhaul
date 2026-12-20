"""Which messages may go to the model (ADR 0025): the visitor's consent, and the country the
trusted edge vouches for. Whether copilot called the model is what the scripted model recorded."""

import secrets
from collections.abc import Callable

import pytest

from .conftest import Copilot, Options, answer

pytestmark = pytest.mark.integration

EDGE_TOKEN = secrets.token_urlsafe(32)
COUNT = "How many drones?"


def _edge(country: str, *, secret: str | None = EDGE_TOKEN) -> dict[str, str]:
    headers = {"X-Skyhaul-Country": country}
    if secret is not None:
        headers["X-Skyhaul-Edge"] = secret
    return headers


def test_an_unknown_country_gets_the_rules(copilot_with: Callable[[Options], Copilot]) -> None:
    copilot = copilot_with(Options(allow_unknown_country=False))

    reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)

    assert reply == {"kind": "text", "text": "Drones in your sandbox: 1."}
    assert copilot.model.calls(COUNT) == []


@pytest.mark.parametrize(("country", "uses_model"), [("US", True), ("DE", False), ("CN", False)])
def test_behind_the_edge_the_visitors_country_decides_the_model(
    copilot_with: Callable[[Options], Copilot], country: str, uses_model: bool
) -> None:
    copilot = copilot_with(Options(allow_unknown_country=False, edge_token=EDGE_TOKEN))

    copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True, headers=_edge(country))

    assert len(copilot.model.calls(COUNT)) == uses_model


@pytest.mark.parametrize(("country", "uses_model"), [("IL", True), ("US", False)])
def test_a_country_list_keeps_the_model_to_those_countries(
    copilot_with: Callable[[Options], Copilot], country: str, uses_model: bool
) -> None:
    copilot = copilot_with(
        Options(
            allow_unknown_country=False,
            edge_token=EDGE_TOKEN,
            gemini_countries=frozenset({"IL"}),
        )
    )

    copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True, headers=_edge(country))

    assert len(copilot.model.calls(COUNT)) == uses_model


def test_a_country_sent_without_the_edges_secret_gets_the_rules(
    copilot_with: Callable[[Options], Copilot],
) -> None:
    copilot = copilot_with(Options(allow_unknown_country=False, edge_token=EDGE_TOKEN))

    copilot.as_(copilot.visitor()).say(
        COUNT, adult_notice_accepted=True, headers=_edge("US", secret=None)
    )

    assert copilot.model.calls(COUNT) == []


def test_the_model_needs_the_adult_notice(copilot: Copilot) -> None:
    copilot.as_(copilot.visitor()).say(COUNT)

    assert copilot.model.calls(COUNT) == []


def test_an_eligible_message_is_answered_by_the_model(copilot: Copilot) -> None:
    copilot.model.script("Is it landed?", answer("The drone is landed."))

    reply = copilot.as_(copilot.visitor()).say("Is it landed?", adult_notice_accepted=True)

    assert reply == {"kind": "text", "text": "The drone is landed."}
