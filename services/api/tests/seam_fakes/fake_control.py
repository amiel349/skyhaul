"""A fake of the simulator control API for the sandbox manager (``ControlClient``).

It keeps the drones of each namespace in memory, as the simulator does: ``spawn`` gives the
next ``<ns>-dNNN``, ``reset`` removes them all, ``add_fault`` records the fixed body per drone
(``faults``). With ``heartbeats`` on (the default) a spawn
also plays the ingestor for the new drone's first HEARTBEAT: it writes ``drone:<id>`` and
publishes ``drone.state``, so a start reaches RUNNING without RabbitMQ or a simulator.

Tests coordinate with it without sleeping: ``hold_spawn(n)`` makes the n-th spawn wait on
``release()`` and ``wait_for(predicate)`` blocks until a recorded call makes it true.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final

import redis
from skyhaul_api.sandbox.control import FAULT_BODIES, ControlError, FaultAction
from skyhaul_contracts.message import format_ts
from skyhaul_fleet_core.keys import EVENTS_CHANNEL, drone_state_key
from skyhaul_fleet_core.live_state import read_live_state

WAIT_S: Final = 10.0


class FakeControl:
    def __init__(self, redis_url: str, *, heartbeats: bool = True) -> None:
        self._redis = redis.Redis.from_url(redis_url)
        self.heartbeats = heartbeats
        self.fail_spawn = False
        self.drones: dict[str, list[str]] = {}
        self.spawns: list[tuple[str, dict[str, float]]] = []
        self.resets: list[str] = []
        self.faults: list[tuple[str, dict[str, object]]] = []
        self._counters: dict[str, int] = {}
        self._changed = threading.Condition()
        self._hold_at: int | None = None
        self._held = threading.Event()
        self._released = threading.Event()
        self._hold_reset = False

    # -- ControlClient -------------------------------------------------------------------

    def spawn(self, namespace: str, home: dict[str, float]) -> str:
        with self._changed:
            call = len(self.spawns) + 1
            self.spawns.append((namespace, dict(home)))
            self._changed.notify_all()
        if call == self._hold_at:
            self._wait_released()
        if self.fail_spawn:
            raise ControlError("spawn: HTTP 500")
        with self._changed:
            number = self._counters.get(namespace, 0) + 1
            self._counters[namespace] = number
            drone_id = f"{namespace}-d{number:03d}"
            self.drones.setdefault(namespace, []).append(drone_id)
            self._changed.notify_all()
        if self.heartbeats:
            self.heartbeat(drone_id)
        return drone_id

    def reset(self, namespace: str) -> None:
        with self._changed:
            self.resets.append(namespace)
            self._changed.notify_all()
        if self._hold_reset:
            self._wait_released()
        with self._changed:
            self.drones.pop(namespace, None)
            self._counters.pop(namespace, None)
            self._changed.notify_all()

    def add_fault(self, drone_id: str, action: FaultAction) -> None:
        """Records the body the real client would send, as the simulator would get it."""
        with self._changed:
            self.faults.append((drone_id, dict(FAULT_BODIES[action])))
            self._changed.notify_all()

    # -- test controls -------------------------------------------------------------------

    def heartbeat(self, drone_id: str) -> None:
        """What the ingestor does with a drone's first HEARTBEAT."""
        now = json.dumps(format_ts(datetime.now(UTC)))
        self._redis.hset(
            drone_state_key(drone_id),
            mapping={"flight_state": '"LANDED"', "armed": "false", "last_heartbeat_at": now},
        )
        state = read_live_state(self._redis.hgetall(drone_state_key(drone_id)))
        event = {"event": "drone.state", "data": {"drone_id": drone_id, "state": state}}
        self._redis.publish(EVENTS_CHANNEL, json.dumps(event))

    def hold_spawn(self, call: int) -> None:
        """The ``call``-th spawn (1-based) waits inside the call until ``release()``."""
        self._hold_at = call

    def hold_resets(self) -> None:
        """Every reset waits inside the call until ``release()``."""
        self._hold_reset = True

    def wait_held(self) -> None:
        assert self._held.wait(WAIT_S), "no call reached the hold"

    def release(self) -> None:
        self._released.set()

    def wait_for(self, predicate: Callable[[FakeControl], bool]) -> None:
        with self._changed:
            assert self._changed.wait_for(lambda: predicate(self), WAIT_S), "fake never got there"

    def close(self) -> None:
        self.release()
        self._redis.close()

    def _wait_released(self) -> None:
        self._held.set()
        assert self._released.wait(WAIT_S), "the test never released the held call"
