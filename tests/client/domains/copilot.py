"""The copilot's HTTP operations: the two the chat journey uses, and the probes the copilot's
API layer asserts on whatever the status."""

import json
from collections.abc import Collection, Mapping
from http import HTTPStatus
from typing import Any, Final, Literal, cast

from tests.client.base import ApiBase
from tests.client.models import ApiModel
from tests.client.redaction import Secret
from tests.client.route import Route
from tests.client.routes import (
    CLEAR_COPILOT_CONVERSATION,
    CONFIRM_COPILOT_PROPOSAL,
    SEND_COPILOT_MESSAGE,
)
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
        return CopilotProposal.model_validate(
            self._post(SEND_COPILOT_MESSAGE, body, expect=HTTPStatus.OK)
        )

    def confirm(self, proposal_id: str) -> ConfirmReply:
        return ConfirmReply.model_validate(
            self._post(CONFIRM_COPILOT_PROPOSAL, expect=HTTPStatus.OK, id=proposal_id)
        )

    def say(
        self,
        message: str,
        *,
        adult_notice_accepted: bool = False,
        map_point: Mapping[str, float] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """The reply (200), a text or a proposal, as the contract's ``MessageReply``.
        ``headers`` are what the trusted edge adds (its country and secret)."""
        body = _message(message, adult_notice_accepted, map_point)
        reply = self._post(SEND_COPILOT_MESSAGE, body, expect=HTTPStatus.OK, headers=headers)
        return cast(dict[str, Any], reply)

    def ask(
        self,
        message: str,
        *,
        adult_notice_accepted: bool = False,
        headers: Mapping[str, str] | None = None,
    ) -> ProbeAnswer:
        """Send a message and keep the answer whatever its status: a refusal, an outage (503)
        or a reply."""
        body = _message(message, adult_notice_accepted, None)
        return self.send_raw(json.dumps(body).encode(), headers=headers)

    def send_raw(
        self,
        content: bytes,
        *,
        headers: Mapping[str, str] | None = None,
        watch: Collection[str] = (),
    ) -> ProbeAnswer:
        """A message body as it is, valid JSON or not. ``watch``: strings to look for in the
        answer (``ProbeAnswer.mentioned``)."""
        return self._transport.probe(
            SEND_COPILOT_MESSAGE.method,
            SEND_COPILOT_MESSAGE.target(),
            content=content,
            secret_headers={name: Secret(value) for name, value in (headers or {}).items()},
            watch=watch,
        )

    def confirm_answer(self, proposal_id: str) -> dict[str, Any]:
        """The whole answer to a confirm (200): every accepted step with its card, and the
        failed one."""
        answer = self._post(CONFIRM_COPILOT_PROPOSAL, expect=HTTPStatus.OK, id=proposal_id)
        return cast(dict[str, Any], answer)

    def ask_to_confirm(self, proposal_id: str) -> ProbeAnswer:
        return self._probe(CONFIRM_COPILOT_PROPOSAL, None, id=proposal_id)

    def new_chat(self) -> None:
        """Forget the conversation (204)."""
        self._delete(CLEAR_COPILOT_CONVERSATION)

    def ask_for_new_chat(self) -> ProbeAnswer:
        return self._probe(CLEAR_COPILOT_CONVERSATION, None)

    def readiness(self) -> ProbeAnswer:
        return self._probe(COPILOT_READYZ, None)

    def _probe(self, route: Route, content: bytes | None, **params: str) -> ProbeAnswer:
        return self._transport.probe(route.method, route.target(**params), content=content)


def _message(
    text: str, adult_notice_accepted: bool, map_point: Mapping[str, float] | None
) -> dict[str, object]:
    body: dict[str, object] = {"text": text, "adult_notice_accepted": adult_notice_accepted}
    if map_point is not None:
        body["map_point"] = dict(map_point)
    return body
