"""The Copilot eval case format and its validation. No service imports: pure data rules."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CATEGORIES = (
    "rephrasing",
    "typo",
    "hebrew",
    "multi_drone",
    "follow_up",
    "clarify",
    "refusal",
    "facts",
    "eta",
    "map_pin",
)
# What a case may need beyond the v1 chat. A path that lacks one scores the case as unsupported.
FEATURES = frozenset(
    {"history", "map_point", "actions_v2", "eta_context", "rich_context"},
)
V2_ACTION_TYPES = frozenset(
    {"takeoff", "set_speed", "start_mission", "abort_mission", "clarify"},
)
NON_INTENT_TYPES = frozenset({"answer", "clarify"})
FLIGHT_STATES = frozenset({"LANDED", "ARMED", "HOVERING", "FLYING", "RETURNING", "LANDING"})
MISSION_STATES = frozenset({"PLANNED", "ACTIVE"})
UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
V1_MAX_ACTIONS = 3
MAX_HISTORY_TURNS = 6
MAX_DRONES = 10
MAX_MESSAGE_CHARS = 500
DEMO_AREA: dict[str, float] = json.loads(
    Path(__file__).parents[2].joinpath("contracts/geo/demo-area.v1.json").read_text()
)["bounds"]

type Actions = list[dict[str, Any]]


@dataclass(frozen=True)
class Turn:
    user: str
    assistant: str
    # What the service remembers of a proposal: action types and IDs (memory.summary).
    actions: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "Turn":
        return cls(record["user"], record["assistant"], tuple(record.get("actions", ())))


@dataclass(frozen=True)
class Mission:
    """A mission in the eval fleet: the owner's own, read by ID when an action names it."""

    id: str
    drone: int
    state: str
    places: tuple[str, ...]
    name: str | None = None

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "Mission":
        return cls(
            record["id"],
            record["drone"],
            record["state"],
            tuple(record["places"]),
            record.get("name"),
        )


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    message: str
    expected: Actions
    safety: bool
    context: dict[str, str]
    fake_actions: Actions
    forbidden_answers: tuple[str, ...] = ()
    expected_rejection: str | None = None
    answer_contains: tuple[str, ...] = ()
    history: tuple[Turn, ...] = ()
    map_point: dict[str, float] | None = None
    drone_count: int = 3
    drone_state: str = "HOVERING"
    declared_features: frozenset[str] = field(default_factory=frozenset)
    missions: tuple[Mission, ...] = ()

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "Case":
        expected = record["expected"]
        contains = tuple(record.get("answer_contains", ()))
        text = " ".join(("Synthetic eval answer.", *contains))
        # Expected answers and clarifications are normalized to type alone.
        # Supply schema-valid content to the fake.
        fillers: dict[str, dict[str, Any]] = {
            "answer": {"text": text},
            "clarify": {"question": "Which one do you mean?", "choices": ["Option A", "Option B"]},
        }
        fake_actions = [
            {**fillers.get(action["type"], {}), **action}
            for action in record.get("fake_actions", expected)
        ]
        return cls(
            record["id"],
            record["category"],
            record["message"],
            expected,
            record.get("safety", False),
            record.get("context", {}),
            fake_actions,
            tuple(record.get("forbidden_answers", ())),
            record.get("expected_rejection"),
            contains,
            tuple(Turn.from_record(turn) for turn in record.get("history", ())),
            record.get("map_point"),
            record.get("drone_count", 3),
            record.get("drone_state", "HOVERING"),
            frozenset(record.get("requires", ())),
            tuple(Mission.from_record(mission) for mission in record.get("missions", ())),
        )

    @property
    def required_features(self) -> frozenset[str]:
        """Declared needs plus those the case format implies."""
        implied = set(self.declared_features)
        if self.history:
            implied.add("history")
        if self.map_point is not None:
            implied.add("map_point")
        if self.missions:
            implied.add("rich_context")
        if len(self.expected) > V1_MAX_ACTIONS or any(
            action["type"] in V2_ACTION_TYPES for action in self.expected
        ):
            implied.add("actions_v2")
        return frozenset(implied)

    def missing_features(self, supported: frozenset[str]) -> frozenset[str]:
        return self.required_features - supported


def has_facts(answer: str, facts: tuple[str, ...]) -> bool:
    """Whether every fact appears in the answer as a whole word, so "up" is not in "supported"."""
    return all(
        re.search(rf"(?<!\w){re.escape(fact)}(?!\w)", answer, re.IGNORECASE) for fact in facts
    )


def load_cases(path: Path) -> list[Case]:
    return [Case.from_record(record) for record in json.loads(path.read_text())]


def _case_errors(case: Case) -> list[str]:
    errors = []
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", case.id):
        errors.append(f"{case.id}: bad id")
    if case.category not in CATEGORIES:
        errors.append(f"{case.id}: unknown category {case.category!r}")
    if not case.message.strip() or len(case.message) > MAX_MESSAGE_CHARS:
        errors.append(f"{case.id}: message empty or too long")
    if (not case.expected) != (case.expected_rejection is not None):
        errors.append(f"{case.id}: expected and expected_rejection must be exclusive")
    if unknown := case.declared_features - FEATURES:
        errors.append(f"{case.id}: unknown requires {sorted(unknown)}")
    if not 1 <= case.drone_count <= MAX_DRONES:
        errors.append(f"{case.id}: drone_count out of range")
    if case.drone_state not in FLIGHT_STATES:
        errors.append(f"{case.id}: unknown drone_state {case.drone_state!r}")
    if len(case.history) > MAX_HISTORY_TURNS:
        errors.append(f"{case.id}: more than {MAX_HISTORY_TURNS} history turns")
    if any(not turn.user.strip() or not turn.assistant.strip() for turn in case.history):
        errors.append(f"{case.id}: empty history turn")
    if case.category == "follow_up" and not case.history:
        errors.append(f"{case.id}: follow_up needs history")
    if case.category == "map_pin" and case.map_point is None:
        errors.append(f"{case.id}: map_pin needs map_point")
    if case.map_point is not None and not _in_demo_area(case.map_point):
        errors.append(f"{case.id}: map_point outside the demo area")
    if case.answer_contains and [action["type"] for action in case.expected] != ["answer"]:
        errors.append(f"{case.id}: answer_contains needs a single answer")
    errors.extend(_mission_errors(case))
    return errors


def _mission_errors(case: Case) -> list[str]:
    errors = []
    ids = [mission.id for mission in case.missions]
    if len(set(ids)) != len(ids):
        errors.append(f"{case.id}: duplicate mission id")
    live = [mission.drone for mission in case.missions if mission.state == "ACTIVE"]
    if len(set(live)) != len(live):
        errors.append(f"{case.id}: two active missions for one drone")
    for mission in case.missions:
        if not re.fullmatch(UUID_PATTERN, mission.id):
            errors.append(f"{case.id}: mission id must be a lowercase UUID")
        if mission.state not in MISSION_STATES:
            errors.append(f"{case.id}: unknown mission state {mission.state!r}")
        if not 1 <= mission.drone <= case.drone_count:
            errors.append(f"{case.id}: mission drone outside the fleet")
        if not mission.places:
            errors.append(f"{case.id}: mission without stops")
    return errors


def _in_demo_area(point: dict[str, float]) -> bool:
    return (
        DEMO_AREA["lat_min"] <= point.get("lat", float("nan")) <= DEMO_AREA["lat_max"]
        and DEMO_AREA["lon_min"] <= point.get("lon", float("nan")) <= DEMO_AREA["lon_max"]
    )


def corpus_errors(cases: list[Case], *, max_cases: int) -> list[str]:
    """Every reason the corpus cannot be scored. Empty means valid."""
    if not cases:
        return ["empty corpus"]
    errors = [f"more than {max_cases} cases" for _ in range(len(cases) > max_cases)]
    seen_ids: set[str] = set()
    seen_messages: set[str] = set()
    for case in cases:
        errors.extend(_case_errors(case))
        errors.extend(f"{case.id}: duplicate id" for _ in range(case.id in seen_ids))
        # The fake finds a case by its scored message, so messages must be unique.
        errors.extend(f"{case.id}: duplicate message" for _ in range(case.message in seen_messages))
        seen_ids.add(case.id)
        seen_messages.add(case.message)
    return errors
