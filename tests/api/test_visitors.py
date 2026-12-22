"""Visitors of the public demo, through the API of the deployed stack. What each sees on the
open page is ``tests/ui/test_visitor_isolation.py``."""

from __future__ import annotations

from typing import NamedTuple

import pytest

from tests.client.client import VisitorSession
from tests.client.models import SandboxState
from tests.client.refusal import refused
from tests.infra.skyhaul import Skyhaul


class Visit(NamedTuple):
    """A visitor whose one-drone simulation is running."""

    visitor: VisitorSession
    drone_id: str


def start_visit(skyhaul: Skyhaul) -> Visit:
    visitor = skyhaul.new_api_visitor()
    run = visitor.api.sandbox.start(drone_count=1)
    skyhaul.waiter.wait_until(
        visitor.api.sandbox.current,
        lambda sandbox: sandbox is not None and sandbox.state is SandboxState.RUNNING,
        description="the visitor's sandbox to start",
    )
    (drone_id,) = run.drone_ids
    return Visit(visitor, drone_id)


@pytest.mark.real_sim
class TestVisitorIsolation:
    @pytest.fixture
    def two_visits(self, skyhaul: Skyhaul) -> tuple[Visit, Visit]:
        return start_visit(skyhaul), start_visit(skyhaul)

    def test_visitor_is_told_another_visitors_drone_does_not_exist(
        self, two_visits: tuple[Visit, Visit]
    ) -> None:
        a, b = two_visits

        # The drone exists and its owner is served it, so the refusal below is about who asks.
        assert b.visitor.api.drones.get(b.drone_id).id == b.drone_id
        with refused(404, "not_found"):  # not 403: the server does not confirm it exists
            a.visitor.api.drones.get(b.drone_id)
