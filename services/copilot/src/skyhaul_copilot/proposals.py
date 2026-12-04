"""Single-use proposal storage and ordered fleet dispatch."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import redis

from skyhaul_copilot.access import ChatError, Owner, unavailable
from skyhaul_copilot.snapshot import load_snapshot
from skyhaul_copilot.steps import PlanUnavailable, Step, plan, waypoint

LIFETIME_S = 60
ASK_AGAIN = "Things changed. Please ask again."


def _key(owner: Owner, proposal_id: UUID) -> str:
    return f"copilot:proposal:{owner.user_id}:{owner.namespace}:{proposal_id}"


class Proposals:
    def __init__(self, cache: redis.Redis) -> None:
        self._cache = cache

    def create(
        self, owner: Owner, actions: list[dict[str, Any]], steps: tuple[Step, ...]
    ) -> dict[str, Any]:
        proposal_id = uuid4()
        record = {"actions": actions, "steps": [step.identity() for step in steps]}
        try:
            seconds, micros = self._cache.time()
            expires_ms = (seconds + LIFETIME_S) * 1000 + micros // 1000
            if not self._cache.set(
                _key(owner, proposal_id), json.dumps(record), pxat=expires_ms, nx=True
            ):
                raise unavailable()
        except redis.RedisError:
            raise unavailable() from None
        return {
            "kind": "proposal",
            "proposal_id": str(proposal_id),
            "expires_at": datetime.fromtimestamp(expires_ms / 1000, UTC).isoformat(),
            "steps": [step.card() for step in steps],
        }

    def take(self, owner: Owner, proposal_id: UUID) -> tuple[list[dict[str, Any]], list[object]]:
        try:
            raw = self._cache.getdel(_key(owner, proposal_id))
        except redis.RedisError:
            raise unavailable() from None
        if raw is None:
            raise ChatError(404, "proposal_unavailable", ASK_AGAIN)
        try:
            record = json.loads(raw)
            actions, steps = record["actions"], record["steps"]
        except (TypeError, ValueError, KeyError, RecursionError):
            raise unavailable() from None
        if (
            not isinstance(actions, list)
            or not 1 <= len(actions) <= 3
            or not isinstance(steps, list)
        ):
            raise unavailable()
        return actions, steps

    def confirm(self, fleet: httpx.Client, owner: Owner, proposal_id: UUID) -> dict[str, Any]:
        actions, previous = self.take(owner, proposal_id)
        snapshot = load_snapshot(fleet, owner)
        try:
            steps = plan(fleet, snapshot, actions)
        except (KeyError, TypeError, ValueError):
            raise unavailable() from None
        except PlanUnavailable:
            raise ChatError(409, "proposal_changed", ASK_AGAIN) from None
        if not steps or [step.identity() for step in steps] != previous:
            raise ChatError(409, "proposal_changed", ASK_AGAIN)
        return execute(fleet, proposal_id, steps)


@dataclass(frozen=True)
class Dispatch:
    path: str
    body: dict[str, object]
    status: int
    mission: bool
    idempotent: bool


def _dispatch(step: Step) -> Dispatch:
    if step.operation == "abort_return_home":
        return Dispatch(
            f"missions/{step.mission_id}/abort", {"action": "RETURN_HOME"}, 202, True, False
        )
    if step.operation in ("create_mission", "create_and_start_mission"):
        return Dispatch(
            "missions",
            {
                "drone_id": step.drone_id,
                "waypoints": [waypoint(place_id) for place_id in step.place_ids],
                "start": step.operation == "create_and_start_mission",
            },
            201,
            True,
            True,
        )
    payload = waypoint(step.place_ids[0]) if step.operation == "goto" else {}
    return Dispatch(
        f"drones/{step.drone_id}/commands",
        {"type": step.operation.upper(), "payload": payload},
        202,
        False,
        True,
    )


def _execute_step(fleet: httpx.Client, step: Step, key: str) -> dict[str, Any]:
    dispatch = _dispatch(step)
    headers = {"Idempotency-Key": key} if dispatch.idempotent else {}
    response = fleet.post(dispatch.path, json=dispatch.body, headers=headers)
    if response.status_code != dispatch.status:
        raise DispatchFailed(
            {
                401: "Your session has expired.",
                403: "The fleet API denied this step.",
                404: "The drone or mission is no longer available.",
                409: "The fleet state changed before this step.",
                422: "The fleet API rejected this step.",
                429: "The fleet API rate limit was reached.",
                503: "The fleet API could not confirm this step. Check the fleet before retrying.",
            }.get(response.status_code, "The fleet API returned an unexpected response.")
        )
    body = response.json()
    accepted: dict[str, Any] = {"step": step.card(), "status": "accepted"}
    if dispatch.mission:
        mission = body["mission"]
        if mission["drone_id"] != step.drone_id:
            raise ValueError("unexpected mission")
        mission_id = UUID(mission["id"])
        if step.operation == "abort_return_home" and mission_id != step.mission_id:
            raise ValueError("unexpected mission")
        accepted["mission_id"] = str(mission_id)
        commands = body["commands"]
    else:
        commands = [body]
    if not isinstance(commands, list) or any(
        command["drone_id"] != step.drone_id for command in commands
    ):
        raise ValueError("unexpected command")
    types = tuple(command["type"] for command in commands)
    expected = {
        "create_mission": ((),),
        "create_and_start_mission": (("START_MISSION",), ("ARM", "START_MISSION")),
        "abort_return_home": (("RETURN_HOME",),),
    }.get(step.operation, ((step.operation.upper(),),))
    if types not in expected:
        raise ValueError("unexpected command")
    accepted["command_ids"] = [str(UUID(command["id"])) for command in commands]
    return accepted


class DispatchFailed(Exception):
    """The fleet API explicitly rejected a step."""


def execute(fleet: httpx.Client, proposal_id: UUID, steps: tuple[Step, ...]) -> dict[str, Any]:
    accepted: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        try:
            accepted.append(_execute_step(fleet, step, f"copilot-{proposal_id.hex}-{index}"))
        except DispatchFailed as error:
            reason = str(error)
        except (httpx.RequestError, ValueError, KeyError, TypeError, AttributeError):
            reason = "The fleet API did not confirm this step. Check the fleet before asking again."
        else:
            continue
        return {
            "text": "Stopped at the first failed step.",
            "accepted": accepted,
            "failed": {"step": step.card(), "status": "failed", "reason": reason},
        }
    return {"text": "The fleet API accepted the proposal.", "accepted": accepted}
