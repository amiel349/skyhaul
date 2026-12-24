"""The fleet domain over HTTP (#25, #27): the drone registry, the drone list and detail with
the Redis latest state, and the stored telemetry history. Moved from the integration folder
in phase 4 of docs/architecture/test-architecture.md. Which role may call what is the
permission matrix (test_permissions.py); the response shapes are the contract tests'."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from skyhaul_fleet_core.models import AuditEntry, Drone, Role, Telemetry
from sqlalchemy import select

from tests.client.models import GeoPoint
from tests.client.refusal import refused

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


def test_a_drone_is_registered_read_and_soft_deleted_and_its_id_is_never_reused(
    skyhaul: Skyhaul,
) -> None:
    admin, viewer = skyhaul.actor(Role.ADMIN), skyhaul.actor(Role.VIEWER)
    drone_id = _new_id("reg")

    created = admin.api.drones.register(drone_id, "Test drone", HOME)

    assert created.home == HOME
    assert viewer.api.drones.get(drone_id).id == drone_id
    with refused(409, "drone_id_taken"):
        admin.api.drones.register(drone_id, "Test drone", HOME)

    admin.api.drones.remove(drone_id)

    with refused(404, "not_found"):
        viewer.api.drones.get(drone_id)
    assert drone_id not in {d.id for d in viewer.api.drones.list(limit=200).items}
    with refused(409, "drone_id_taken"):
        admin.api.drones.register(drone_id, "Test drone", HOME)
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
    skyhaul: Skyhaul, change: dict[str, object], field: str
) -> None:
    admin = skyhaul.actor(Role.ADMIN)
    with refused(422) as refusal:
        admin.api.drones.register(_new_id("edge"), "Test drone", HOME, body=change)
    assert field in refusal.value.fields


def test_an_unknown_drone_is_404_to_read_and_to_delete(skyhaul: Skyhaul) -> None:
    admin, viewer = skyhaul.actor(Role.ADMIN), skyhaul.actor(Role.VIEWER)
    with refused(404, "not_found"):
        admin.api.drones.get("no-such-drone")
    with refused(404, "not_found"):
        viewer.api.drones.get("no-such-drone")
    with refused(404, "not_found"):
        admin.api.drones.remove("no-such-drone")


@pytest.mark.parametrize("role", [Role.VIEWER, Role.DISPATCHER, Role.ADMIN])
def test_every_role_reads_telemetry_newest_first(skyhaul: Skyhaul, role: Role) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 3)

    response = skyhaul.actor(role).api.drones.telemetry(drone_id)

    assert response.status_code == 200
    assert [item.payload["i"] for item in response.data.items] == [2, 1, 0]


def test_telemetry_has_pages_of_50_without_gaps(skyhaul: Skyhaul) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 60)
    drones = skyhaul.actor(Role.VIEWER).api.drones

    first = drones.telemetry(drone_id).data
    second = drones.telemetry(drone_id, cursor=first.next_cursor).data

    assert (len(first.items), len(second.items)) == (50, 10)
    assert [item.payload["i"] for item in first.items + second.items] == list(range(59, -1, -1))
    assert second.next_cursor is None
    assert len(drones.telemetry(drone_id, limit=200).data.items) == 60


def test_telemetry_is_filtered_by_type_and_time(skyhaul: Skyhaul) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 30)
    since, until = ((T0 + timedelta(seconds=s)).isoformat() for s in (10, 20))

    response = skyhaul.actor(Role.VIEWER).api.drones.telemetry(
        drone_id, kind="POSITION", since=since, until=until
    )

    assert [item.payload["i"] for item in response.data.items] == [19, 17, 15, 13, 11]


@pytest.mark.parametrize(
    ("limit", "kind"),
    [
        pytest.param(201, None, id="limit over 200"),
        pytest.param(None, "HEARTBEAT", id="type that is not stored"),
    ],
)
def test_a_bad_telemetry_query_is_a_400(
    skyhaul: Skyhaul, limit: int | None, kind: str | None
) -> None:
    drone_id = _drone_with_telemetry(skyhaul, 1)

    response = skyhaul.actor(Role.VIEWER).api.drones.telemetry(drone_id, limit=limit, kind=kind)

    assert response.status_code == 400
    assert response.error == "bad_request"


def test_telemetry_of_an_unknown_drone_is_a_404(skyhaul: Skyhaul) -> None:
    response = skyhaul.actor(Role.VIEWER).api.drones.telemetry("no-such-drone")

    assert response.status_code == 404
    assert response.error == "not_found"


def test_the_drone_list_and_detail_carry_the_redis_latest_state(skyhaul: Skyhaul) -> None:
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
    viewer = skyhaul.actor(Role.VIEWER).api.drones

    states = {d.id: d.state for d in viewer.list(limit=200).items}
    detail = viewer.get(with_state)

    assert states[without] is None
    state = states[with_state]
    assert state is not None
    assert (state.flight_state, state.armed, state.battery_pct) == ("HOVERING", True, 77.5)
    assert state.position == GeoPoint(lat=32.1, lon=34.9)
    assert state.est_remaining_s is None
    assert detail.state == state
