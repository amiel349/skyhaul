"""Give one E2E attempt a private, one-use reply from the stack's fake Gemini."""

import json
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from http import HTTPStatus
from uuid import uuid4

from tests.client.transport import HttpTransport


class ScriptedChat:
    def __init__(self, transport: HttpTransport, cleanup: ExitStack) -> None:
        self._transport = transport
        self._cleanup = cleanup

    def reply_to(self, prompt: str, *, actions: Sequence[Mapping[str, object]]) -> str:
        """Register a reply to a unique message. The suffix also prevents rules fallback."""
        message = f"{prompt} [case {uuid4().hex}]"
        # Copilot reads the model's actions v2 document (ADR 0025).
        output = json.dumps({"schema_version": 2, "actions": list(actions)})
        body = {
            "status": "completed",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": output}]}],
        }
        self._cleanup.callback(self._discard, message)
        self._transport.request(
            "POST",
            "/control/replies",
            expect=HTTPStatus.CREATED,
            body={"message": message, "status": HTTPStatus.OK, "body": body},
        )
        return message

    def _discard(self, message: str) -> None:
        self._transport.request(
            "DELETE", "/control/replies", expect=HTTPStatus.NO_CONTENT, body={"message": message}
        )
