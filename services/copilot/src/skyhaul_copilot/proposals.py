"""Single-use proposal storage and ordered fleet dispatch."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, NamedTuple
from uuid import UUID, uuid4

import httpx
import redis
from skyhaul_contracts.eta import Point

from skyhaul_copilot.access import ChatError, Owner, unavailable
from skyhaul_copilot.places import in_demo_area
from skyhaul_copilot.snapshot import load_snapshot
from skyhaul_copilot.steps import ALTITUDE_M, PlanUnavailable, Step, plan, waypoint

LIFETIME_S = 60
MAX_ACTIONS = 10  # actions v2 (ADR 0025); the rules parser writes at most 3.
ASK_AGAIN = "Things changed. Please ask again."
BATTERY_WARNING = "Battery may not last the trip"


def _key(owner: Owner, proposal_id: UUID) -> str:
    return f"copilot:proposal:{owner.user_id}:{owner.namespace}:{proposal_id}"


class Proposals:
    def __init__(self, cache: redis.Redis) -> None:
        self._cache = cache

    def create(
        self,
        owner: Owner,
        actions: list[dict[str, Any]],
        steps: tuple[Step, ...],
        map_pin: Point | None = None,
    ) -> dict[str, Any]:
        proposal_id = uuid4()
        # The stored steps are the card's steps, one for one. The ETA is left out: confirm
        # re-plans from the drone's new position, so its estimate always differs a little.
        # The clicked point stays with its proposal, so confirm flies to the same point.
        record: dict[str, Any] = {"actions": actions, "steps": [step.identity() for step in steps]}
        if map_pin is not None:
            record["map_pin"] = {"lat": map_pin.lat, "lon": map_pin.lon}
        try:
            seconds, micros = self._cache.time()
            expires_ms = (seconds + LIFETIME_S) * 1000 + micros // 1000
            if not self._cache.set(
                _key(owner, proposal_id), json.dumps(record), pxat=expires_ms, nx=True
            ):
                raise unavailable()
        except redis.RedisError:
            raise unavailable() from None
        # Name drones by number, not by their stored name, which is untrusted text.
        low = sorted({int(step.drone_id[-3:]) for step in steps if step.eta.battery_warning})
        warning = f"{BATTERY_WARNING}: " + ", ".join(f"drone {n}" for n in low) if low else None
        return {
            "kind": "proposal",
            "proposal_id": str(proposal_id),
            "expires_at": datetime.fromtimestamp(expires_ms / 1000, UTC).isoformat(),
            "steps": [step.display() for step in steps],
            **({"warning": warning} if warning else {}),
        }

    def take(self, owner: Owner, proposal_id: UUID) -> "Stored":
        try:
            raw = self._cache.getdel(_key(owner, proposal_id))
        except redis.RedisError:
            raise unavailable() from None
        if raw is None:
            raise ChatError(404, "proposal_unavailable", ASK_AGAIN)
        try:
            record = json.loads(raw)
            actions, steps = record["actions"], record["steps"]
            pin = record.get("map_pin")
            map_pin = None if pin is None else Point(float(pin["lat"]), float(pin["lon"]))
        except (TypeError, ValueError, KeyError, RecursionError):
            raise unavailable() from None
        if (
            not isinstance(actions, list)
            or not 1 <= len(actions) <= MAX_ACTIONS
            or not isinstance(steps, list)
            or (map_pin is not None and not in_demo_area(map_pin))
        ):
            raise unavailable()
        return Stored(actions, steps, map_pin)

    def confirm(self, fleet: httpx.Client, owner: Owner, proposal_id: UUID) -> dict[str, Any]:
        actions, previous, map_pin = self.take(owner, proposal_id)
        snapshot = replace(load_snapshot(fleet, owner), map_pin=map_pin)
        try:
            steps = plan(fleet, snapshot, actions)
        except (KeyError, TypeError, ValueError):
            raise unavailable() from None
        except PlanUnavailable:
            raise ChatError(409, "proposal_changed", ASK_AGAIN) from None
        if not steps or [step.identity() for step in steps] != previous:
            raise ChatError(409, "proposal_changed", ASK_AGAIN)
        return execute(fleet, proposal_id, steps)


class Stored(NamedTuple):
    """A taken proposal: its actions, the card's step identities and the clicked point."""

    actions: list[dict[str, Any]]
    steps: list[object]
    map_pin: Point | None


@dataclass(frozen=True)
class Dispatch:
    """One fleet API request. A step sends one, or two for a takeoff that arms first."""

    path: str
    body: dict[str, object] | None
    status: int
    mission: bool
    idempotent: bool
    # The command types the response may hold, in order. A mission start may arm first:
    # the fleet API decides from the live state at launch.
    expected: tuple[tuple[str, ...], ...]
    key_suffix: str = ""


def _command(step: Step, kind: str, payload: Mapping[str, object], suffix: str = "") -> Dispatch:
    return Dispatch(
        f"drones/{step.drone_id}/commands",
        {"type": kind, "payload": dict(payload)},
        202,
        False,
        True,
        ((kind,),),
        suffix,
    )


def _dispatches(step: Step) -> tuple[Dispatch, ...]:
    if step.operation == "abort_return_home":
        return (
            Dispatch(
                f"missions/{step.mission_id}/abort",
                {"action": "RETURN_HOME"},
                202,
                True,
                False,
                (("RETURN_HOME",),),
            ),
        )
    if step.operation == "start_mission":
        # No Idempotency-Key on this endpoint: a repeat is a 409, since only PLANNED starts.
        return (
            Dispatch(
                f"missions/{step.mission_id}/start",
                None,
                202,
                True,
                False,
                (("START_MISSION",), ("ARM", "START_MISSION")),
            ),
        )
    if step.operation in ("create_mission", "create_and_start_mission"):
        start = step.operation == "create_and_start_mission"
        launch = ("ARM", "START_MISSION") if step.arms_drone else ("START_MISSION",)
        return (
            Dispatch(
                "missions",
                {
                    "drone_id": step.drone_id,
                    "waypoints": [waypoint(place_id, step.map_pin) for place_id in step.place_ids],
                    "start": start,
                    **(
                        {"expected_flight_state": "LANDED" if step.arms_drone else "ARMED"}
                        if start
                        else {}
                    ),
                },
                201,
                True,
                True,
                (launch if start else (),),
            ),
        )
    if step.operation == "takeoff":
        takeoff = _command(step, "TAKEOFF", {"altitude_m": ALTITUDE_M})
        return (_command(step, "ARM", {}, "-arm"), takeoff) if step.arms_drone else (takeoff,)
    if step.operation == "set_speed":
        return (_command(step, "SET_SPEED", {"speed_mps": step.speed_mps}),)
    payload = waypoint(step.place_ids[0], step.map_pin) if step.operation == "goto" else {}
    return (_command(step, step.operation.upper(), payload),)


def _accepted(step: Step, dispatch: Dispatch, response: httpx.Response) -> dict[str, Any]:
    """The command IDs (and mission ID) of one accepted request, checked against the step."""
    body = response.json()
    accepted: dict[str, Any] = {}
    if dispatch.mission:
        mission = body["mission"]
        if mission["drone_id"] != step.drone_id:
            raise ValueError("unexpected mission")
        mission_id = UUID(mission["id"])
        if step.mission_id is not None and mission_id != step.mission_id:
            raise ValueError("unexpected mission")
        accepted["mission_id"] = str(mission_id)
        commands = body["commands"]
    else:
        commands = [body]
    if not isinstance(commands, list) or any(
        command["drone_id"] != step.drone_id for command in commands
    ):
        raise ValueError("unexpected command")
    if tuple(command["type"] for command in commands) not in dispatch.expected:
        raise ValueError("unexpected command")
    accepted["command_ids"] = [str(UUID(command["id"])) for command in commands]
    return accepted


_UNCERTAIN = "The fleet API did not confirm this step. Check the fleet before asking again."
_REJECTIONS = {
    400: "The fleet API rejected this step.",
    401: "Your session has expired.",
    403: "The fleet API denied this step.",
    404: "The drone or mission is no longer available.",
    409: "The fleet state changed before this step.",
    422: "The fleet API rejected this step.",
    429: "The fleet API rate limit was reached.",
}


def _failure(response: httpx.Response, step: Step, *, first: bool) -> dict[str, Any]:
    if first and response.status_code == 409 and step.operation == "create_and_start_mission":
        body = response.json()
        if isinstance(body, dict) and body.get("error") == "flight_state_changed":
            raise ChatError(409, "proposal_changed", ASK_AGAIN)

    if response.status_code in _REJECTIONS:
        return {"reason": _REJECTIONS[response.status_code], "uncertain": False}

    failure: dict[str, Any] = {"reason": _UNCERTAIN, "uncertain": True}
    if response.status_code == 503 and step.operation == "create_and_start_mission":
        mission_id = response.headers.get("X-Mission-Id")
        if mission_id is not None:
            failure["mission_id"] = str(UUID(mission_id))
            ids = response.headers.get("X-Confirmed-Command-Ids", "")
            failure["command_ids"] = (
                [str(UUID(item.strip())) for item in ids.split(",")] if ids else []
            )
            if response.headers.get("X-Dispatch-Uncertain") == "false":
                failure.update(
                    reason="The fleet API could not complete the launch.", uncertain=False
                )
    return failure


def _send(
    fleet: httpx.Client,
    key: str,
    step: Step,
    dispatch: Dispatch,
    done: dict[str, Any],
    *,
    first: bool,
) -> dict[str, Any] | None:
    """Post one request. None when Fleet accepted it (its IDs are added to done), else why not."""
    headers = {"Idempotency-Key": key + dispatch.key_suffix} if dispatch.idempotent else {}
    try:
        response = fleet.post(dispatch.path, json=dispatch.body, headers=headers)
        if response.status_code != dispatch.status:
            return _failure(response, step, first=first)
        part = _accepted(step, dispatch, response)
    except (
        httpx.RequestError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
    ):
        return {"reason": _UNCERTAIN, "uncertain": True}
    done["command_ids"].extend(part["command_ids"])
    if "mission_id" in part:
        done["mission_id"] = part["mission_id"]
    return None


def execute(fleet: httpx.Client, proposal_id: UUID, steps: tuple[Step, ...]) -> dict[str, Any]:
    """Run the steps in order and stop at the first failure. Ten actions can mean about twenty
    requests, within the fleet API's 30 commands a minute per sandbox; a 429 part way is
    reported like any other failed step, after the accepted ones."""
    accepted: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        done: dict[str, Any] = {"step": step.card(), "status": "accepted", "command_ids": []}
        key = f"copilot-{proposal_id.hex}-{index}"
        for dispatch in _dispatches(step):
            first = not accepted and not done["command_ids"]
            failure = _send(fleet, key, step, dispatch, done, first=first)
            if failure is None:
                continue
            # Commands of this step that Fleet accepted before it failed (ARM before TAKEOFF).
            if done["command_ids"]:
                failure["command_ids"] = [*done["command_ids"], *failure.get("command_ids", [])]
            return {
                "text": "Stopped at the first failed step.",
                "accepted": accepted,
                "failed": {"step": step.card(), "status": "failed", **failure},
            }
        accepted.append(done)
    return {"text": "The fleet API accepted the proposal.", "accepted": accepted}
