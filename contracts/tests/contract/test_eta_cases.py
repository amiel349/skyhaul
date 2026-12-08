"""The shared ETA test vectors (contracts/eta/README.md, ADR 0025).

These tests check the file itself. The fleet API and the web each run every case against their
own implementation of the formula.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

ETA = Path(__file__).resolve().parents[2] / "eta"
AREA = Path(__file__).resolve().parents[2] / "geo" / "demo-area.v1.json"


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return json.loads((ETA / "cases.schema.json").read_text())


@pytest.fixture(scope="module")
def cases() -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = json.loads((ETA / "cases.json").read_text())["cases"]
    return data


def test_schema_is_valid_draft_2020_12(schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(schema)


def test_cases_file_matches_its_schema(schema: dict[str, Any]) -> None:
    Draft202012Validator(schema).validate(json.loads((ETA / "cases.json").read_text()))


def test_ground_start_needs_a_takeoff_altitude(
    schema: dict[str, Any], cases: list[dict[str, Any]]
) -> None:
    (landed,) = (c for c in cases if c["name"] == "landed-one-stop-mission")
    bad = landed["input"] | {"takeoff_altitude_m": None}
    validator = Draft202012Validator(schema["$defs"]["Input"] | {"$defs": schema["$defs"]})
    assert not validator.is_valid(bad)


def test_case_names_are_unique(cases: list[dict[str, Any]]) -> None:
    names = [case["name"] for case in cases]
    assert len(names) == len(set(names))


def test_every_point_is_inside_the_demo_area(cases: list[dict[str, Any]]) -> None:
    box = json.loads(AREA.read_text())["bounds"]
    for case in cases:
        given = case["input"]
        for point in [given["position"], given["home"], *given["targets"]]:
            assert box["lat_min"] <= point["lat"] <= box["lat_max"], case["name"]
            assert box["lon_min"] <= point["lon"] <= box["lon_max"], case["name"]


def test_no_estimate_means_no_stops_and_no_warning(cases: list[dict[str, Any]]) -> None:
    for case in (c for c in cases if c["expected"]["eta_s"] is None):
        assert case["expected"] == {"eta_s": None, "stops_s": [], "battery_warning": False}


def test_an_estimate_has_one_time_per_stop_in_order(cases: list[dict[str, Any]]) -> None:
    for case in (c for c in cases if c["expected"]["eta_s"] is not None):
        stops = case["expected"]["stops_s"]
        assert len(stops) == len(case["input"]["targets"]), case["name"]
        assert stops == sorted(stops), case["name"]
        assert stops[-1] <= case["expected"]["eta_s"], case["name"]


def test_cases_cover_every_rule(cases: list[dict[str, Any]]) -> None:
    def some(predicate: Any) -> bool:
        return any(predicate(c["input"], c["expected"]) for c in cases)

    def estimate(expected: dict[str, Any]) -> bool:
        return expected["eta_s"] is not None

    assert some(lambda i, e: i["link"] == "LOST" and not estimate(e))
    assert some(lambda i, e: i["flight_state"] == "LANDING" and not estimate(e))
    assert some(lambda i, e: i["flight_state"] == "HOVERING" and not i["targets"])
    assert some(lambda i, e: i["flight_state"] == "LANDED" and not i["targets"])
    assert some(lambda i, e: i["flight_state"] == "LANDED" and estimate(e))
    assert some(lambda i, e: i["flight_state"] == "ARMED" and len(i["targets"]) > 1)
    assert some(lambda i, e: i["flight_state"] == "FLYING" and len(i["targets"]) > 1)
    assert some(lambda i, e: i["lands_at_end"] and estimate(e))
    assert some(lambda i, e: e["eta_s"] == 0)
    assert some(lambda i, e: i["cruise_mps"] < 10)
    assert some(lambda i, e: i["cruise_mps"] > 10)
    assert some(lambda i, e: e["battery_warning"])
    assert some(lambda i, e: i["est_remaining_s"] is not None and not e["battery_warning"])
    assert some(lambda i, e: i["est_remaining_s"] is None and estimate(e))
