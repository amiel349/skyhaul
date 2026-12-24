"""The facts the model gets with a message (ADR 0025), read back from what the scripted model
recorded, and the fleet reads behind them."""

import json
from http import HTTPStatus

import pytest
from copilot_fakes.fake_fleet import Visitor, alert, drone

from .conftest import Copilot, answer

pytestmark = pytest.mark.integration

ASK = "Is it landed?"


def test_the_model_gets_only_allowlisted_sandbox_fields(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    visitor.alerts = [alert(visitor.own, acknowledged=True)]
    copilot.model.script(ASK, answer("Yes."))

    copilot.as_(visitor).say(ASK, adult_notice_accepted=True)

    facts = copilot.model.sandbox_data(ASK)
    # The fleet also sent the raw name, the home, the heartbeat and update times and the
    # mission id: none of them reaches the model.
    assert facts["drones"] == [
        {
            "id": visitor.own,
            "name": "Sandbox drone 1",
            "state": {"flight_state": "LANDED", "link": "UP", "armed": False, "battery_pct": 80},
        }
    ]
    assert facts["recent_alerts"] == [
        {"drone_id": visitor.own, "code": "LINK_LOST", "severity": "WARNING"}
    ]
    assert {key for place in facts["places"] for key in place} == {
        "id",
        "name",
        "name_he",
        "aliases",
    }


def test_repeated_mission_failures_do_not_hide_a_low_battery_from_the_model(
    copilot: Copilot,
) -> None:
    visitor = copilot.visitor()
    visitor.alerts = [
        alert(visitor.own, "MISSION_FAILED", raised_at=f"2026-12-14T10:0{minute}:00Z")
        for minute in (3, 2, 1)
    ] + [alert(visitor.own, "LOW_BATTERY", raised_at="2026-12-14T10:00:00Z")]
    copilot.model.script(ASK, answer("Yes."))

    copilot.as_(visitor).say(ASK, adult_notice_accepted=True)

    assert copilot.model.sandbox_data(ASK)["recent_alerts"] == [
        {"drone_id": visitor.own, "code": "MISSION_FAILED", "severity": "WARNING"},
        {"drone_id": visitor.own, "code": "LOW_BATTERY", "severity": "WARNING"},
    ]


def _south_of_azrieli(copilot: Copilot) -> Visitor:
    """Landed at home, 0.009 degrees south of Azrieli Towers: 1000 m, 200 s at 5 m/s."""
    visitor = copilot.visitor()
    visitor.drones = [
        drone(
            visitor.own,
            home={"lat": 32.065, "lon": 34.7912},
            position={
                "lat": 32.065,
                "lon": 34.7912,
                "altitude_m": 0.0,
                "heading_deg": 0,
                "ground_speed_mps": 0,
            },
            cruise_mps=5.0,
            est_remaining_s=1500,
        )
    ]
    return visitor


def test_the_model_gets_the_servers_times_but_never_the_home_point(copilot: Copilot) -> None:
    visitor = _south_of_azrieli(copilot)
    copilot.model.script("How long to Azrieli?", answer("About 4 minutes."))

    copilot.as_(visitor).say("How long to Azrieli?", adult_notice_accepted=True)

    (facts,) = copilot.model.sandbox_data("How long to Azrieli?")["drones"]
    # Landed: a 40 m climb at 3 m/s, then 200 s, as on the card.
    assert facts["to_places"]["azrieli-towers"] == {"distance_m": 1000, "eta": "about 4 min"}
    # The drone stands at home: the model learns that, but not the home's coordinates.
    assert (facts["position"]["at"], "home" in facts) == ("home", False)


def test_the_proposal_card_carries_the_time_to_destination(copilot: Copilot) -> None:
    visitor = _south_of_azrieli(copilot)

    reply = copilot.as_(visitor).say("Send drone 1 to Azrieli")

    # Landed: a 40 m climb at 3 m/s, then 200 s.
    (step,) = reply["steps"]
    assert (step["eta_s"], step["stop_eta_s"]) == (213, [213])


def test_the_snapshot_reads_use_the_callers_token(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    copilot.model.script(ASK, answer("Yes."))

    copilot.as_(visitor).say(ASK, adult_notice_accepted=True)

    assert {"drones", "alerts", "missions"} <= set(visitor.paths())
    assert {seen.authorization for seen in visitor.requests} == {visitor.authorization}


def test_an_admin_finds_its_drone_beyond_the_first_page(copilot: Copilot) -> None:
    visitor = copilot.visitor(role="admin")
    staff = [drone(f"staff-d{n:03}") for n in range(1, 4)]
    visitor.override("drones", HTTPStatus.OK, {"items": staff, "next_cursor": "more"})

    reply = copilot.as_(visitor).say("How many drones?")

    assert reply["text"] == "Drones in your sandbox: 1."
    assert f"drones/{visitor.own}" in visitor.paths()


def test_the_model_context_omits_sensitive_fleet_text(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    visitor.drones = [drone(visitor.own, name="alice@example.invalid")]
    visitor.alerts = [alert(visitor.own, message="Device log from 192.0.2.2")]
    copilot.model.script(ASK, answer("Yes."))

    copilot.as_(visitor).say(ASK, adult_notice_accepted=True)

    sent = json.dumps(copilot.model.calls(ASK))
    assert "alice@example.invalid" not in sent
    assert "192.0.2.2" not in sent
