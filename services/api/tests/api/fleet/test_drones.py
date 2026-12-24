"""The fleet domain over HTTP (#25, #27): the drone registry, the drone list and detail with
the Redis latest state, and the stored telemetry history. Moved from the integration folder
in phase 4 of docs/architecture/test-architecture.md. Which role may call what is the
permission matrix (test_permissions.py); the response shapes are the contract tests'."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_fleet_core.models import AuditEntry, Drone, Role, Telemetry
from sqlalchemy import select

from tests.client.client import SkyhaulApi
from tests.client.models import GeoPoint

if TYPE_CHECKING:  # the fixture's type; pytest finds the fixture by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

HOME = GeoPoint(lat=52.1, lon=4.3)
T0 = datetime(2026, 11, 20, 12, tzinfo=UTC)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _drone_with_telemetry(skyhaul: Skyhaul, count: int) -> str:
    """A drone with ``count`` stored messages, one a second from ``T0``: BATTERY on even
    seconds, POSITION on odd ones. Written as the ingestor would store them."""
    drone_id = _new_id("tl")
    with skyhaul.database() as db:
        db.add(Drone(id=drone_id, name="T", home_lat=32.0, home_lon=34.8))
        db.flush()
        for i in range(count):
            db.add(
                Telemetry(
                    msg_id=uuid.uuid4(),
                    drone_id=drone_id,
                    type="POSITION" if i % 2 else "BATTERY",
                    ts=T0 + timedelta(seconds=i),
                    correlation_id=None,
                    payload={"i": i},
                )
            )
        db.commit()
    return drone_id


def test_a_registered_drone_can_be_read(admin: SkyhaulApi, viewer: SkyhaulApi) -> None:
    drone_id = _new_id("reg")

    response = admin.drones.register(drone_id, "Test drone", HOME)

    assert response.status_code == HTTPStatus.CREATED
    assert response.data.home == HOME
    assert viewer.drones.get(drone_id).data.id == drone_id


def test_a_drone_id_that_is_taken_is_a_409(admin: SkyhaulApi) -> None:
    drone_id = _new_id("reg")
    assert admin.drones.register(drone_id, "Test drone", HOME).status_code == HTTPStatus.CREATED

    response = admin.drones.register(drone_id, "Test drone", HOME)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "drone_id_taken"


def test_a_removed_drone_is_gone_and_its_id_is_never_reused(
    skyhaul: Skyhaul, admin: SkyhaulApi, viewer: SkyhaulApi
) -> None:
    drone_id = _new_id("reg")
    assert admin.drones.register(drone_id, "Test drone", HOME).status_code == HTTPStatus.CREATED

    assert admin.drones.remove(drone_id).status_code == HTTPStatus.NO_CONTENT

    removed = viewer.drones.get(drone_id)
    assert removed.status_code == HTTPStatus.NOT_FOUND
    assert removed.error == "not_found"
    assert drone_id not in {d.id for d in viewer.drones.list(limit=200).data.items}
    again = admin.drones.register(drone_id, "Test drone", HOME)
    assert again.status_code == HTTPStatus.CONFLICT
    assert again.error == "drone_id_taken"
    with skyhaul.database() as db:
        audited = db.scalars(
            select(AuditEntry.action)
            .where(AuditEntry.target_id == drone_id)
            .order_by(AuditEntry.id)
        )
        assert list(audited) == ["drone.create", "drone.delete"]


@pytest.mark.parametrize(
    ("change", "field"),
    [
        pytest.param({"id": "ab\n"}, "id", id="trailing newline id"),
        pytest.param({"home": {"lat": 0, "lon": 180}}, "home.lon", id="lon 180"),
    ],
)
def test_registration_refuses_a_trailing_newline_id_and_lon_180(
    admin: SkyhaulApi, change: dict[str, object], field: str
) -> None:
    response = admin.drones.register(_new_id("edge"), "Test drone", HOME, body=change)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert field in response.fields


@pytest.mark.parametrize("role", [Role.VIEWER, Role.ADMIN])
def test_reading_an_unknown_drone_is_a_404(skyhaul: Skyhaul, role: Role) -> None:
    response = skyhaul.actor(role).api.drones.get("no-such-drone")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


def test_removing_an_unknown_drone_is_a_404(admin: SkyhaulApi) -> None:
    response = admin.drones.remove("no-such-drone")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


@pytest.mark.parametrize("role", [Role.VIEWER, Role.DISPATCHER, Role.ADMIN])
def test_every_role_reads_telemetry_newest_first(skyhaul: Skyhaul, role: Role) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 3)

    response = skyhaul.actor(role).api.drones.telemetry(drone_id)

    assert response.status_code == HTTPStatus.OK
    assert [item.payload["i"] for item in response.data.items] == [2, 1, 0]


def test_telemetry_has_pages_of_50_without_gaps(skyhaul: Skyhaul, viewer: SkyhaulApi) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 60)

    first = viewer.drones.telemetry(drone_id).data
    second = viewer.drones.telemetry(drone_id, cursor=first.next_cursor).data

    assert (len(first.items), len(second.items)) == (50, 10)
    assert [item.payload["i"] for item in first.items + second.items] == list(range(59, -1, -1))
    assert second.next_cursor is None
    assert len(viewer.drones.telemetry(drone_id, limit=200).data.items) == 60


def test_telemetry_is_filtered_by_type_and_time(skyhaul: Skyhaul, viewer: SkyhaulApi) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 30)
    since, until = ((T0 + timedelta(seconds=s)).isoformat() for s in (10, 20))

    response = viewer.drones.telemetry(drone_id, kind="POSITION", since=since, until=until)

    assert [item.payload["i"] for item in response.data.items] == [19, 17, 15, 13, 11]


@pytest.mark.parametrize(
    ("limit", "kind"),
    [
        pytest.param(201, None, id="limit over 200"),
        pytest.param(None, "HEARTBEAT", id="type that is not stored"),
    ],
)
def test_a_bad_telemetry_query_is_a_400(
    skyhaul: Skyhaul, viewer: SkyhaulApi, limit: int | None, kind: str | None
) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 1)

    response = viewer.drones.telemetry(drone_id, limit=limit, kind=kind)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.error == "bad_request"


def test_telemetry_of_an_unknown_drone_is_a_404(viewer: SkyhaulApi) -> None:
    response = viewer.drones.telemetry("no-such-drone")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


def test_the_drone_list_and_detail_carry_the_redis_latest_state(
    skyhaul: Skyhaul, viewer: SkyhaulApi
) -> None:
    with_state, without = _drone_with_telemetry(skyhaul, 0), _drone_with_telemetry(skyhaul, 0)
    fields = {
        "flight_state": "HOVERING",
        "armed": True,
        "battery_pct": 77.5,
        "lat": 32.1,
        "lon": 34.9,
        "altitude_m": 20,
        "heading_deg": 90,
        "ground_speed_mps": 0,
        "link": "UP",
        "ts": "2026-11-25T10:00:00.000Z",
    }
    skyhaul.set_live_state(with_state, fields)

    states = {d.id: d.state for d in viewer.drones.list(limit=200).data.items}
    detail = viewer.drones.get(with_state).data

    assert states[without] is None
    state = states[with_state]
    assert state is not None
    assert (state.flight_state, state.armed, state.battery_pct) == ("HOVERING", True, 77.5)
    assert state.position == GeoPoint(lat=32.1, lon=34.9)
    assert state.est_remaining_s is None
    assert detail.state == state
