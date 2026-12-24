"""What stays in-process of the control API: the start refusals, which never get as far as
serving, and the reset whose publisher fence cannot be confirmed, which a real broker cannot be
made to hold. Everything else is tested over HTTP on a real broker (``tests/api``)."""

import os
import secrets
import subprocess
import sys
from http import HTTPStatus

import pytest
from sim_support.config import sim_config
from sim_support.fakes import FakeBroker
from skyhaul_drone_sim.handlers import registry
from skyhaul_drone_sim.simulator import Simulator

CFG = sim_config()
AUTH = {"Authorization": f"Bearer {CFG.control_token}"}


@pytest.mark.parametrize(
    ("token", "error"),
    [
        (None, "SIM_CONTROL_TOKEN must be set"),
        ("x" * 31, "SIM_CONTROL_TOKEN must be at least 32 characters"),
    ],
)
def test_unset_or_short_token_refuses_to_start_naming_the_variable(
    token: str | None, error: str
) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "RABBITMQ_HOST": "127.0.0.1",
        "RABBITMQ_USER": "sim",
        "RABBITMQ_PASSWORD": secrets.token_hex(8),
    }
    if token is not None:
        env["SIM_CONTROL_TOKEN"] = token

    done = subprocess.run(
        [sys.executable, "-m", "skyhaul_drone_sim"],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert done.returncode == 2
    assert error in done.stderr
    if token is not None:
        assert token not in done.stderr


def test_a_reset_whose_publisher_fence_is_not_confirmed_answers_503_and_a_retry_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = Simulator(
        CFG,
        registry=registry,
        consumer_connect=FakeBroker().connect,
        publisher_connect=FakeBroker().connect,
    )
    api = sim.app.test_client()
    api.post("/drones", json={"namespace": "w1", "count": 2}, headers=AUTH)
    # The publisher is running and its message in flight never finishes within the fence.
    monkeypatch.setattr(sim.publisher, "is_alive", lambda: True)
    monkeypatch.setattr(sim.publisher, "wait_for_in_flight", lambda timeout_s: False)

    unconfirmed = api.post("/reset", json={"namespace": "w1"}, headers=AUTH)
    monkeypatch.setattr(sim.publisher, "wait_for_in_flight", lambda timeout_s: True)
    retried = api.post("/reset", json={"namespace": "w1"}, headers=AUTH)

    assert unconfirmed.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert (unconfirmed.json or {})["error"] == "reset_unconfirmed"
    # The board was reset the first time: the retry finds nothing left and a newer epoch.
    assert retried.json == {"namespace": "w1", "drones_removed": 0, "jobs_removed": 0, "epoch": 2}
