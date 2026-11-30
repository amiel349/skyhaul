"""The fleet's drones, through the deployed API and its database."""

from __future__ import annotations

from tests.infra.namespace import Namespace
from tests.infra.skyhaul import Skyhaul


def test_registered_drone_is_visible_through_the_api_and_the_database(
    skyhaul: Skyhaul, namespace: Namespace
) -> None:
    spec = namespace.drone_spec()

    skyhaul.api.drones.register(spec.id, spec.name, spec.home)

    served = skyhaul.api.drones.get(spec.id)
    assert (served.name, served.home) == (spec.name, spec.home)
    row = skyhaul.db.postgres.drone(spec.id)
    assert row is not None
    assert (row.name, row.namespace, row.deleted) == (spec.name, namespace.name, False)
