"""The two HTTP operations the chat journey uses."""

from typing import Literal

from tests.infra.api.base import ApiBase
from tests.infra.api.models import ApiModel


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
    prefix = "/api/v1/copilot"

    def propose(self, message: str, *, adult_notice_accepted: bool) -> CopilotProposal:
        body = {"text": message, "adult_notice_accepted": adult_notice_accepted}
        return CopilotProposal.model_validate(self._post("/messages", body, expect=200))

    def confirm(self, proposal_id: str) -> ConfirmReply:
        return ConfirmReply.model_validate(
            self._post(f"/proposals/{proposal_id}/confirm", expect=200)
        )
