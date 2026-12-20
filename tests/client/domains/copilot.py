"""The copilot's HTTP operations: the two the chat journey uses, and the probes the copilot's
API layer asserts on whatever the status."""

import json
from typing import Final, Literal

from tests.client.base import ApiBase
from tests.client.models import ApiModel
from tests.client.route import Route
from tests.client.routes import CONFIRM_COPILOT_PROPOSAL, SEND_COPILOT_MESSAGE
from tests.client.transport import ProbeAnswer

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
    def propose(self, message: str, *, adult_notice_accepted: bool) -> CopilotProposal:
        body = {"text": message, "adult_notice_accepted": adult_notice_accepted}
        return CopilotProposal.model_validate(self._post(SEND_COPILOT_MESSAGE, body, expect=200))

    def confirm(self, proposal_id: str) -> ConfirmReply:
        return ConfirmReply.model_validate(
            self._post(CONFIRM_COPILOT_PROPOSAL, expect=200, id=proposal_id)
        )

    def ask(self, message: str, *, adult_notice_accepted: bool = False) -> ProbeAnswer:
        """Send a message and keep the answer whatever its status: a refusal, an outage (503)
        or a reply."""
        body = {"text": message, "adult_notice_accepted": adult_notice_accepted}
        return self._probe(SEND_COPILOT_MESSAGE, json.dumps(body).encode())

    def ask_to_confirm(self, proposal_id: str) -> ProbeAnswer:
        return self._probe(CONFIRM_COPILOT_PROPOSAL, None, id=proposal_id)

    def readiness(self) -> ProbeAnswer:
        return self._probe(COPILOT_READYZ, None)

    def _probe(self, route: Route, content: bytes | None, **params: str) -> ProbeAnswer:
        return self._transport.probe(route.method, route.target(**params), content=content)
