"""The two HTTP operations the chat journey uses."""

from typing import Literal

from tests.client.base import ApiBase
from tests.client.models import ApiModel
from tests.client.routes import CONFIRM_COPILOT_PROPOSAL, SEND_COPILOT_MESSAGE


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
    def propose(self, message: str, *, adult_notice_accepted: bool) -> CopilotProposal:
        body = {"text": message, "adult_notice_accepted": adult_notice_accepted}
        return CopilotProposal.model_validate(self._post(SEND_COPILOT_MESSAGE, body, expect=200))

    def confirm(self, proposal_id: str) -> ConfirmReply:
        return ConfirmReply.model_validate(
            self._post(CONFIRM_COPILOT_PROPOSAL, expect=200, id=proposal_id)
        )
