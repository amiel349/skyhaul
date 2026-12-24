"""The copilot's HTTP operations. ``raw`` is the door for a message body no method can
send."""

from collections.abc import Mapping
from typing import Any, Final, Literal, cast

from tests.client.answer import ANY_SUCCESS, Answer, Request, as_sent
from tests.client.base import ApiBase, nothing, operation
from tests.client.models import ApiModel
from tests.client.redaction import Secret
from tests.client.route import Route
from tests.client.routes import (
    CLEAR_COPILOT_CONVERSATION,
    CONFIRM_COPILOT_PROPOSAL,
    SEND_COPILOT_MESSAGE,
)

COPILOT_READYZ: Final = Route("GET", "", "/readyz", "copilotReadyz")
"""The copilot's readiness check, which Compose probes. The one route written here and not in
``routes.py``: that file is generated from the contracts, and copilot's contract is its chat
API only. The fleet's ``READYZ`` there is ``/api/v1/readyz``, another service's route."""


class CopilotProposal(ApiModel):
    kind: Literal["proposal"]
    proposal_id: str


class AcceptedStep(ApiModel):
    command_ids: tuple[str, ...]


class FailedStep(ApiModel):
    reason: str


class ConfirmReply(ApiModel):
    accepted: tuple[AcceptedStep, ...]
    failed: FailedStep | None = None


class CopilotApi(ApiBase):
    @operation
    def propose(self, message: str, *, adult_notice_accepted: bool) -> Request[CopilotProposal]:
        body = {"text": message, "adult_notice_accepted": adult_notice_accepted}
        return Request(SEND_COPILOT_MESSAGE, CopilotProposal.model_validate, body=body)

    @operation
    def confirm(self, proposal_id: str) -> Request[ConfirmReply]:
        return Request(
            CONFIRM_COPILOT_PROPOSAL, ConfirmReply.model_validate, params={"id": proposal_id}
        )

    @operation
    def say(
        self,
        message: str,
        *,
        adult_notice_accepted: bool = False,
        map_point: Mapping[str, float] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Request[dict[str, Any]]:
        """The reply (200), a text or a proposal, as the contract's ``MessageReply``.
        ``headers`` are what the trusted edge adds (its country and secret)."""
        body: dict[str, object] = {
            "text": message,
            "adult_notice_accepted": adult_notice_accepted,
        }
        if map_point is not None:
            body["map_point"] = dict(map_point)
        secret = {name: Secret(value) for name, value in (headers or {}).items()}
        return Request(SEND_COPILOT_MESSAGE, _reply, body=body, secret_headers=secret)

    def raw(self, content: bytes, *, headers: Mapping[str, str] | None = None) -> Answer[Any]:
        """A message body as it is, valid JSON or not."""
        return self._transport.answer(
            SEND_COPILOT_MESSAGE.method,
            SEND_COPILOT_MESSAGE.target(),
            success=ANY_SUCCESS,
            read=as_sent,
            content=content,
            secret_headers={name: Secret(value) for name, value in (headers or {}).items()},
        )

    @operation
    def confirm_answer(self, proposal_id: str) -> Request[dict[str, Any]]:
        """The whole answer to a confirm (200): every accepted step with its card, and the
        failed one."""
        return Request(CONFIRM_COPILOT_PROPOSAL, _reply, params={"id": proposal_id})

    @operation
    def new_chat(self) -> Request[None]:
        """Forget the conversation (204)."""
        return Request(CLEAR_COPILOT_CONVERSATION, nothing, frozenset({204}))

    @operation
    def readiness(self) -> Request[None]:
        return Request(COPILOT_READYZ, _ignored)


def _reply(body: Any) -> dict[str, Any]:
    return cast(dict[str, Any], body)


def _ignored(body: Any) -> None:
    return None
