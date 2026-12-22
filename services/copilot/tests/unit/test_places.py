"""The place catalog: real points inside the demo area, found by English or Hebrew names."""

import itertools
import json
import math
import re
from pathlib import Path

import pytest
from skyhaul_contracts.eta import Point, distance_m
from skyhaul_copilot.context import NEAR_M
from skyhaul_copilot.places import (
    MAP_PIN,
    PLACE_CHOICES,
    PLACES,
    Place,
    in_demo_area,
    place_id,
)

BOUNDS = json.loads(Path("contracts/geo/demo-area.v1.json").read_text())["bounds"]


@pytest.mark.parametrize("place", PLACES.values(), ids=lambda place: place.name)
def test_catalog_places_are_inside_the_demo_area(place: Place) -> None:
    assert BOUNDS["lat_min"] <= place.lat <= BOUNDS["lat_max"]
    assert BOUNDS["lon_min"] <= place.lon <= BOUNDS["lon_max"]


def test_place_ids_are_lowercase_hyphen_and_never_the_map_pin() -> None:
    assert all(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", key) for key in PLACES)
    assert MAP_PIN not in PLACES
    assert place_id(MAP_PIN) is None


def test_every_place_has_a_hebrew_name() -> None:
    assert all(re.search(r"[א-ת]", place.hebrew[0]) for place in PLACES.values())


def test_places_are_far_enough_apart_to_name_a_point_near_them() -> None:
    points = [Point(place.lat, place.lon) for place in PLACES.values()]

    assert min(distance_m(a, b) for a, b in itertools.combinations(points, 2)) > NEAR_M


@pytest.mark.parametrize(
    ("key", "name"),
    [
        (key, name)
        for key, place in PLACES.items()
        for name in (key, place.name, *place.aliases, *place.hebrew)
    ],
)
def test_every_name_and_alias_finds_its_place(key: str, name: str) -> None:
    # Also proves that no name or alias belongs to two places.
    assert place_id(name) == key


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("  AZRIELI   Center ", "azrieli-towers"),
        ("the Sarona Market", "sarona-market"),
        ("לשרונה", "sarona-market"),
        ('מוזיאון הפלמ"ח', "palmach-museum"),
        ("מוזיאון הפלמח", "palmach-museum"),
        ("לקניון איילון", "ayalon-mall"),
    ],
)
def test_names_match_across_case_spacing_quotes_and_a_leading_to(text: str, key: str) -> None:
    assert place_id(text) == key


@pytest.mark.parametrize("text", ["Jaffa", "here", "ל", "the"])
def test_other_text_is_no_place(text: str) -> None:
    assert place_id(text) is None


def test_the_place_list_names_every_place_once_grouped_by_city() -> None:
    lines = PLACE_CHOICES.splitlines()

    assert lines[0].startswith("I can only fly to these places")
    assert [line.split(":")[0] for line in lines[1:]] == ["Tel Aviv", "Ramat Gan", "Givatayim"]
    listed = [name for line in lines[1:] for name in line.split(": ", 1)[1].split(", ")]
    assert sorted(listed) == sorted(place.name for place in PLACES.values())


@pytest.mark.parametrize(
    ("lat", "lon", "inside"),
    [
        (BOUNDS["lat_min"], BOUNDS["lon_min"], True),
        (BOUNDS["lat_max"], BOUNDS["lon_max"], True),
        (BOUNDS["lat_max"] + 1e-6, BOUNDS["lon_max"], False),
        (BOUNDS["lat_min"], BOUNDS["lon_min"] - 1e-6, False),
        (math.nan, BOUNDS["lon_min"], False),
        (BOUNDS["lat_min"], math.inf, False),
    ],
    ids=["south-west-corner", "north-east-corner", "north", "west", "nan", "infinite"],
)
def test_the_demo_area_includes_its_bounds_only(lat: float, lon: float, inside: bool) -> None:
    assert in_demo_area(Point(lat, lon)) is inside
