"""Reserved simulator namespaces (ADR 0019).

Every namespace starting with ``sb`` belongs to the sandbox manager. Nothing else may use one:
the seed script refuses it, the E2E namespace fixture must refuse it (``is_reserved``), and
the ingestor stores no telemetry rows for drones in one.
"""

from __future__ import annotations

import re
from typing import Final

from skyhaul_fleet_core.models import SANDBOX_NAMESPACE_SQL_PATTERN

SANDBOX_PREFIX: Final = "sb"
SANDBOX_NAMESPACE_RE: Final = re.compile(SANDBOX_NAMESPACE_SQL_PATTERN.removesuffix("$") + r"\Z")


def is_reserved(namespace: str) -> bool:
    """True for any namespace only the sandbox manager may use (the whole ``sb`` prefix)."""
    return namespace.startswith(SANDBOX_PREFIX)


def namespace_of(drone_id: str) -> str:
    """The namespace part of ``<namespace>-dNNN`` (the whole id if it has no ``-``)."""
    return drone_id.split("-", 1)[0]


def is_sandbox_drone(drone_id: str) -> bool:
    return is_reserved(namespace_of(drone_id))
