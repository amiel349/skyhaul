"""The parts of the API's responses that tests read (contracts/openapi/fleet-api.v1.json).

Extra fields are ignored: the response shapes are proven by the contract tests, not here.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, SecretStr


class StaffRole(StrEnum):
    ADMIN = "admin"
    DISPATCHER = "dispatcher"
    VIEWER = "viewer"


class CommandStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    ACKED = "ACKED"
    NACKED = "NACKED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


FINAL_COMMAND_STATUSES: Final = frozenset(
    {CommandStatus.ACKED, CommandStatus.NACKED, CommandStatus.TIMED_OUT, CommandStatus.FAILED}
)


class ApiModel(BaseModel):
    # A validation error must not quote the response: a login response holds a token.
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class User(ApiModel):
    id: str
    email: str
    role: str
    is_active: bool


class LoginResult(ApiModel):
    access_token: SecretStr
    expires_in: int
    user: User


class GeoPoint(ApiModel):
    lat: float
    lon: float


class DroneState(ApiModel):
    flight_state: str | None
    armed: bool | None
    position: GeoPoint | None = None


class Drone(ApiModel):
    id: str
    name: str
    home: GeoPoint
    state: DroneState | None


class Command(ApiModel):
    id: str
    drone_id: str
    type: str
    status: CommandStatus
    nack_reason: str | None
    correlation_id: str
    requested_by: str


class Alert(ApiModel):
    id: str
    drone_id: str
    code: str
    severity: str
    acknowledged_by: str | None
    cleared_at: str | None
