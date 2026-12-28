"""Simple mode (the rules parser) understands every example request the web offers."""

import json
from pathlib import Path

import pytest
from skyhaul_copilot.places import PLACE_CHOICES
from skyhaul_copilot.rules import parse_rules
from skyhaul_copilot.snapshot import Drone, Snapshot

# The chat's own suggestions, which the first-action card offers too (issue 431).
SIMPLE = json.loads(Path("web/src/chat/suggestions.json").read_text())["simple"]
# A visitor's sandbox: drones are called "Sandbox drone N" and numbered in their id.
SANDBOX = Snapshot(tuple(Drone(f"sbaaaaaaaaaa-d00{n}", f"Sandbox drone {n}", {}) for n in (1, 2)))
EXPECTED = {
    "List places": [{"type": "answer", "text": PLACE_CHOICES}],
    "Send drone 1 to Azrieli Towers": [
        {"type": "fly_to", "drone_id": "sbaaaaaaaaaa-d001", "place_id": "azrieli-towers"}
    ],
}


@pytest.mark.parametrize("example", SIMPLE)
def test_each_simple_example_is_understood_without_the_model(example: str) -> None:
    assert parse_rules(example, SANDBOX) == EXPECTED[example]
