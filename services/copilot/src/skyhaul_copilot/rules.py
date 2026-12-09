"""Deterministic parsing for a small set of standalone commands and questions."""

import re
from typing import Any

from skyhaul_copilot.places import MAP_PIN, PLACE_CHOICES, place_id
from skyhaul_copilot.snapshot import Drone, Snapshot

FLY = re.compile(r"(?:send|fly) (?:the )?(?P<drone>.+?) to (?P<place>.+)")
HERE = re.compile(r"(?:send|fly) (?:the )?(?P<drone>.+?) (?P<place>here|there)")
LAND = re.compile(r"land (?:the )?(?P<drone>.+)")
HOME = re.compile(r"(?:return|bring|send) (?:the )?(?P<drone>.+?) (?:home|to base|back to base)")
STATUS = re.compile(r"(?:status of|where is) (?:the )?(?P<drone>.+)")
MISSION = re.compile(r"plan (?:a )?mission for (?:the )?(?P<drone>.+?) to (?P<place>.+)")
# Words for the point picked with Pick on map. Without a map point the scope check refuses it.
PIN_WORDS = frozenset(
    {"here", "there", "this point", "the point", "the pin", "map pin", "the map pin"}
)


def _drone(name: str, snapshot: Snapshot) -> Drone | None:
    number = re.fullmatch(r"drone\s+#?([0-9]{1,3})", name)
    matches = [
        drone
        for drone in snapshot.drones
        if name in (drone.id, drone.name.casefold())
        or (number is not None and drone.id.endswith(f"-d{int(number[1]):03d}"))
    ]
    return matches[0] if len(matches) == 1 else None


def parse_rules(message: str, snapshot: Snapshot) -> list[dict[str, Any]]:
    text = " ".join(message.casefold().split()).removesuffix(".").removesuffix("?")
    if text in {"what places can i fly to", "list places", "where can i fly"}:
        return [{"type": "answer", "text": PLACE_CHOICES}]
    if text in {
        "how many drones",
        "how many drones do i have",
        "how many drones are in my sandbox",
    }:
        count = len(snapshot.drones)
        return [{"type": "answer", "text": f"Drones in your sandbox: {count}."}]
    for operation, pattern in (
        ("return_home", HOME),
        ("land", LAND),
        # "to here" first: HERE alone would read "drone 1 to" as the drone.
        ("fly_to", FLY),
        ("fly_to", HERE),
        ("plan_mission", MISSION),
        ("status", STATUS),
    ):
        match = pattern.fullmatch(text)
        if match is None:
            continue
        drone = _drone(match["drone"], snapshot)
        if drone is None:
            return [{"type": "answer", "text": "Choose a drone in your running sandbox."}]
        if operation == "status":
            state = str(drone.state.get("flight_state", "unknown")).lower()
            return [{"type": "answer", "text": f"{drone.name} has flight state {state}."}]
        action = {"type": operation, "drone_id": drone.id}
        if "place" in match.groupdict():
            place = MAP_PIN if match["place"] in PIN_WORDS else place_id(match["place"])
            if place is None:
                return [{"type": "answer", "text": PLACE_CHOICES}]
            if operation == "plan_mission":
                return [{**action, "place_ids": [place]}]
            action["place_id"] = place
        return [action]
    return []
