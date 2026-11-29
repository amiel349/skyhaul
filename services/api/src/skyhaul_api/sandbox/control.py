"""The only client of the simulator's control API in the fleet API (ADR 0019).

It is the only holder of ``SIM_CONTROL_TOKEN``: the token sits in a private attribute, out of
``repr``, and is sent only to ``SIM_CONTROL_URL`` (redirects are refused, so it can never be
forwarded elsewhere). Errors carry a fixed text with the operation and the HTTP status, never
the simulator's body, the URL or the token. Every call has a 5 s timeout.

Only three calls exist, and their bodies are built here from validated values: spawn one
drone at a home inside the demo area, reset a namespace, and inject one of the visitor's fixed
faults (``FAULT_BODIES``: the action picks a body, nothing else of the request is sent).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final, Protocol

from skyhaul_contracts.topology import DRONE_ID_RE
from skyhaul_fleet_core.namespaces import SANDBOX_NAMESPACE_RE, namespace_of

log = logging.getLogger(__name__)

TIMEOUT_S: Final = 5.0
RESET_ATTEMPTS: Final = 3


class FaultAction(StrEnum):
    """The contract's ``SandboxFaultAction``."""

    LINK_LOSS_30S = "LINK_LOSS_30S"
    NACK_NEXT = "NACK_NEXT"
    BATTERY_DRAIN = "BATTERY_DRAIN"


# The simulator's ``FaultRequest`` for each action (services/drone_sim/openapi.yaml). Every
# fault that can last carries a duration, so none stays on until cleared; NACK_NEXT ends
# after one command. Read-only, so no caller can change what goes out.
FAULT_BODIES: Final[MappingProxyType[FaultAction, MappingProxyType[str, object]]] = (
    MappingProxyType(
        {
            FaultAction.LINK_LOSS_30S: MappingProxyType({"kind": "LINK_LOSS", "duration_s": 30}),
            FaultAction.NACK_NEXT: MappingProxyType({"kind": "NACK_NEXT", "count": 1}),
            FaultAction.BATTERY_DRAIN: MappingProxyType(
                {"kind": "BATTERY_DRAIN", "factor": 20, "duration_s": 60}
            ),
        }
    )
)


class ControlError(Exception):
    """A control API call failed. The message is fixed text: operation and status only."""


class ControlClient(Protocol):
    def spawn(self, namespace: str, home: dict[str, float]) -> str:
        """Spawn the namespace's next drone at ``home``; returns its id."""
        ...

    def reset(self, namespace: str) -> None:
        """Remove everything of the namespace (idempotent; retried on 503)."""
        ...

    def add_fault(self, drone_id: str, action: FaultAction) -> None:
        """Inject the action's fixed fault (``FAULT_BODIES``) into one sandbox drone."""
        ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None  # a 3xx becomes an HTTPError: the token never follows a redirect


class HttpControlClient:
    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url.rstrip("/")
        self.__token = token
        self._opener = urllib.request.build_opener(_NoRedirect())

    def __repr__(self) -> str:
        return "HttpControlClient()"

    def spawn(self, namespace: str, home: dict[str, float]) -> str:
        body = {
            "namespace": _namespace(namespace),
            "count": 1,
            "home": {"lat": float(home["lat"]), "lon": float(home["lon"])},
        }
        reply = self._call("spawn", "POST", "/drones", body)
        drones = reply.get("drones") if isinstance(reply, dict) else None
        if not isinstance(drones, list) or len(drones) != 1:
            raise ControlError("spawn: unexpected reply")
        drone_id = drones[0].get("drone_id") if isinstance(drones[0], dict) else None
        if not isinstance(drone_id, str):
            raise ControlError("spawn: unexpected reply")
        return drone_id

    def reset(self, namespace: str) -> None:
        body = {"namespace": _namespace(namespace)}
        for attempt in range(1, RESET_ATTEMPTS + 1):
            try:
                self._call("reset", "POST", "/reset", body)
                return
            except _Unavailable:
                # Reset happened, but a pre-reset message may still go out: reset again.
                log.warning("simulator reset answered 503 (attempt %d)", attempt)
        raise ControlError("reset: still 503")

    def add_fault(self, drone_id: str, action: FaultAction) -> None:
        path = f"/drones/{urllib.parse.quote(_sandbox_drone(drone_id))}/faults"
        self._call("fault", "POST", path, dict(FAULT_BODIES[FaultAction(action)]))

    def _call(self, operation: str, method: str, path: str, body: dict[str, Any]) -> Any:
        request = urllib.request.Request(  # noqa: S310 - the base URL is checked by config
            self._base_url + path,
            data=json.dumps(body).encode(),
            method=method,
            headers={"Authorization": f"Bearer {self.__token}", "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=TIMEOUT_S) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 503:
                raise _Unavailable(f"{operation}: HTTP 503") from None
            raise ControlError(f"{operation}: HTTP {exc.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ControlError(f"{operation}: {type(exc).__name__}") from None


class _Unavailable(ControlError):
    pass


def _namespace(namespace: str) -> str:
    """Only sandbox namespaces ever reach the simulator from here."""
    if not SANDBOX_NAMESPACE_RE.fullmatch(namespace):
        raise ValueError("not a sandbox namespace")
    return namespace


def _sandbox_drone(drone_id: str) -> str:
    """Only drones of a sandbox namespace ever get a fault from here."""
    if not DRONE_ID_RE.fullmatch(drone_id):
        raise ValueError("not a drone id")
    _namespace(namespace_of(drone_id))
    return drone_id
