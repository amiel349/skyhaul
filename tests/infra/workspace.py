"""The staff side of one test: a namespace of its own, the drones in it, and the simulator
control limited to it.

All of it is opened by the first use. A test that never asks for a drone or the simulator (an
API test of users, a visitor's journey) resets and cleans no namespace and touches the
simulator's control API not at all.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass

from tests.infra.drones.factory import DroneFactory
from tests.infra.namespace import Namespace, Namespaces
from tests.infra.sim.control import ScopedSimulator, SimulatorControl

type DroneFactories = Callable[[Namespace], AbstractContextManager[DroneFactory]]


@dataclass(frozen=True)
class _Opened:
    drones: DroneFactory
    sim: ScopedSimulator


class StaffWorkspace:
    def __init__(
        self,
        namespaces: Namespaces,
        drone_factory_for: DroneFactories,
        simulator: SimulatorControl,
    ) -> None:
        self._namespaces = namespaces
        self._drone_factory_for = drone_factory_for
        self._simulator = simulator
        self._stack = ExitStack()
        self._opened: _Opened | None = None

    @property
    def is_open(self) -> bool:
        return self._opened is not None

    @property
    def drones(self) -> DroneFactory:
        """Drones in this test's namespace."""
        return self._open().drones

    @property
    def sim(self) -> ScopedSimulator:
        """The simulator's control, limited to this test's namespace."""
        return self._open().sim

    def close(self) -> None:
        """Switch the fake drones off, then reset the simulator's namespace and remove its
        drones, even after a failure. Nothing was opened: nothing to do."""
        self._stack.close()

    def _open(self) -> _Opened:
        if self._opened is None:
            namespace = self._stack.enter_context(self._namespaces.owned())
            drones = self._stack.enter_context(self._drone_factory_for(namespace))
            self._opened = _Opened(drones, ScopedSimulator(self._simulator, namespace.name))
        return self._opened
