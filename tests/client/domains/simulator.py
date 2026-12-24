"""The simulator's test-only control API (``services/drone_sim/openapi.yaml``, ADR 0009): its
routes come from ``routes.py`` like every API's. E2E builds on it (``tests/infra/sim/control.py``)
and so does the simulator's API layer. The transport carries the control token."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from http import HTTPStatus
from typing import Final

from pydantic import Field

from tests.client.base import ApiBase
from tests.client.models import ApiModel, GeoPoint
from tests.client.redaction import Secret
from tests.client.route import Route
from tests.client.routes import (
    SIMULATOR_ADD_FAULT,
    SIMULATOR_CLEAR_FAULTS,
    SIMULATOR_DELETE_DRONE,
    SIMULATOR_GET_DRONE,
    SIMULATOR_GET_STATS,
    SIMULATOR_HEALTHZ,
    SIMULATOR_LIST_DRONES,
    SIMULATOR_RESET_NAMESPACE,
    SIMULATOR_SPAWN_DRONES,
)
from tests.client.transport import ProbeAnswer, ServerError

NO_SUCH_ROUTE: Final = Route("GET", "", "/no-such-route", "noSuchRoute")
"""A path the control API does not have: a wrong token must still get 401, before routing."""
RESET_UNCONFIRMED: Final = "reset_unconfirmed"
"""The 503 code of a reset that is done but could not fence a message already being sent
(ADR 0009): ask again."""


class SimulatedPosition(ApiModel):
    lat: float
    lon: float
    altitude_m: float


class SimulatedMission(ApiModel):
    mission_id: str
    state: str
    waypoint_index: int
    waypoints_total: int


class Fault(ApiModel):
    kind: str
    expires_in_s: float | None
    count: int | None = None
    delay_s: float | None = None
    factor: float | None = None
    drift_m: float | None = None


class Job(ApiModel):
    type: str
    period_s: float
    next_due_in_s: float


class SimulatedDrone(ApiModel):
    """A drone as the simulator holds it (``DroneSummary``)."""

    drone_id: str
    state: str
    armed: bool
    pos: SimulatedPosition
    battery_pct: float
    mission: SimulatedMission | None
    faults: tuple[Fault, ...]


class SimulatedDroneDetail(SimulatedDrone):
    """One drone with its target, speed and jobs (``DroneDetail``)."""

    target: Mapping[str, float | None] | None
    cruise_mps: float
    jobs: tuple[Job, ...]


class ResetResult(ApiModel):
    namespace: str
    drones_removed: int
    jobs_removed: int
    epoch: int


class Stats(ApiModel):
    outbox_depth: int
    published: int
    dropped_stale: int
    encode_errors: int
    unknown_drone_commands: int
    nacks_by_reason: Mapping[str, int] = Field(default_factory=dict)
    codec_rejects: Mapping[str, int] = Field(default_factory=dict)


class _Spawned(ApiModel):
    drone_id: str


class _SpawnAnswer(ApiModel):
    drones: tuple[_Spawned, ...]


class _DroneList(ApiModel):
    drones: tuple[SimulatedDrone, ...]


class _FaultAnswer(ApiModel):
    fault: Fault


class SimulatorApi(ApiBase):
    def spawn(
        self,
        namespace: str,
        *,
        count: int = 1,
        home: GeoPoint | None = None,
        battery_pct: float | None = None,
    ) -> tuple[str, ...]:
        """The new drones' ids, in order: ``<namespace>-d001`` after a reset."""
        body: dict[str, object] = {"namespace": namespace, "count": count}
        if home is not None:
            body["home"] = home.model_dump()
        if battery_pct is not None:
            body["battery_pct"] = battery_pct
        answer = _SpawnAnswer.model_validate(
            self._post(SIMULATOR_SPAWN_DRONES, body, expect=HTTPStatus.CREATED)
        )
        return tuple(drone.drone_id for drone in answer.drones)

    def drones(self, namespace: str) -> tuple[SimulatedDrone, ...]:
        answer = self._get(SIMULATOR_LIST_DRONES, query={"namespace": namespace})
        return _DroneList.model_validate(answer).drones

    def drone(self, drone_id: str) -> SimulatedDroneDetail:
        return SimulatedDroneDetail.model_validate(
            self._get(SIMULATOR_GET_DRONE, drone_id=drone_id)
        )

    def remove(self, drone_id: str) -> None:
        self._delete(SIMULATOR_DELETE_DRONE, drone_id=drone_id)

    def add_fault(self, drone_id: str, kind: str, **parameters: int | float) -> Fault:
        """``kind`` with its parameters, as ``FaultRequest`` names them (``duration_s=``,
        ``count=``, ``delay_s=``, ``factor=``, ``drift_m=``)."""
        body = {"kind": kind, **parameters}
        answer = self._post(SIMULATOR_ADD_FAULT, body, expect=HTTPStatus.CREATED, drone_id=drone_id)
        return _FaultAnswer.model_validate(answer).fault

    def clear_faults(self, drone_id: str) -> None:
        self._delete(SIMULATOR_CLEAR_FAULTS, drone_id=drone_id)

    def reset(self, namespace: str) -> ResetResult:
        """One reset; a 503 ``reset_unconfirmed`` raises ``ServerError`` (the caller retries)."""
        answer = self._post(
            SIMULATOR_RESET_NAMESPACE, {"namespace": namespace}, expect=HTTPStatus.OK
        )
        return ResetResult.model_validate(answer)

    def stats(self) -> Stats:
        return Stats.model_validate(self._get(SIMULATOR_GET_STATS))

    def healthy(self) -> bool:
        """``/healthz``: True when every thread and both broker connections run (200), False
        when one is down (503). A 200 whose body is not ``{"status": "ok"}`` raises, so the
        status and the body cannot disagree unseen."""
        try:
            answer = self._get(SIMULATOR_HEALTHZ)
        except ServerError as refused:
            if refused.status == HTTPStatus.SERVICE_UNAVAILABLE:
                return False
            raise
        if answer != {"status": "ok"}:
            raise AssertionError(f"/healthz answered 200 with {answer!r}, not status ok")
        return True

    def attempt(
        self,
        route: Route,
        body: Mapping[str, object] | None = None,
        *,
        authorization: str | None = None,
        watch: Collection[str] = (),
        **params: str,
    ) -> ProbeAnswer:
        """One call whose answer is the point, whatever its status, with ``authorization`` as
        the whole header (``None``: no header). For a client built without a token."""
        headers = {} if authorization is None else {"Authorization": Secret(authorization)}
        target = route.target(**params)
        content = None if body is None else json.dumps(body).encode()
        return self._transport.probe(
            route.method, target, content=content, secret_headers=headers, watch=watch
        )
