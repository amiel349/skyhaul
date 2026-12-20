"""Stateless Gemini Interactions provider for actions v2. Model output remains untrusted data."""

import asyncio
import json
import logging
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import Thread
from typing import Any, cast

import httpx
from jsonschema import Draft202012Validator, ValidationError, validators  # type: ignore[import-untyped]

from skyhaul_copilot.instruction import INSTRUCTION
from skyhaul_copilot.memory import Turn
from skyhaul_copilot.wire import unique_members

DEFAULT_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
log = logging.getLogger(__name__)
TIMEOUT_S = 8
MAX_OUTPUT_TOKENS = 1024  # ten actions plus an answer fit with room to spare
SCHEMA_PATH = Path("contracts/copilot/actions.v2.schema.json")


class ProviderError(Exception):
    """A stable failure code without the provider response or request details.

    Codes: timeout, unavailable (no connection), http_3xx/4xx/5xx (status class), rate_limited,
    incomplete, invalid_output."""


# A second call can help only when the first never got an answer (ADR 0025).
RETRYABLE = frozenset({"timeout", "unavailable", "http_5xx"})


def _text_step(kind: str, value: object) -> dict[str, object]:
    # Unescaped, Hebrew costs about a sixth of its \uXXXX form. A lone surrogate (a model
    # reply can hold one) cannot be sent as UTF-8, so it becomes "?".
    text = json.dumps(value, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8")
    return {"type": kind, "content": [{"type": "text", "text": text}]}


def input_steps(
    message: str, context: dict[str, object], history: Sequence[Turn] = ()
) -> list[dict[str, object]]:
    """Stateless multi-turn input of the Interactions API: earlier turns as user_input and
    model_output steps, then the current message with the facts. Never in the instruction."""
    steps: list[dict[str, object]] = []
    for turn in history:
        steps.append(_text_step("user_input", {"message": turn.user}))
        steps.append(
            _text_step("model_output", {"reply": turn.reply, "proposed": list(turn.actions)})
        )
    steps.append(_text_step("user_input", {"sandbox_data": context, "message": message}))
    return steps


@dataclass(frozen=True)
class GeminiConfig:
    api_key: str = field(repr=False)
    url: str = DEFAULT_URL
    model: str = DEFAULT_MODEL
    timeout_s: float = TIMEOUT_S

    @classmethod
    def from_env(cls) -> "GeminiConfig | None":
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            return None
        return cls(
            key,
            os.getenv("COPILOT_MODEL_URL", DEFAULT_URL),
            os.getenv("COPILOT_MODEL", DEFAULT_MODEL),
        )


def _generation_schema(node: object) -> object:
    """Encode the same variants for Gemini. Distinct action enums make the branches disjoint.

    `maxItems` is left out: Gemini refuses the v2 schema ("too many states for serving")
    with the 10-action cap on a nested array. The validator still enforces every limit on
    the reply, and the instruction names the cap."""
    if isinstance(node, list):
        return [_generation_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {
        ("anyOf" if key == "oneOf" else key): _generation_schema(value)
        for key, value in node.items()
        if key not in {"$schema", "const", "maxItems"}
    }
    if "const" in node:
        result["enum"] = [node["const"]]
    return result


def _ecma_pattern(
    validator: Any, pattern: str, value: object, schema: dict[str, Any]
) -> Iterator[ValidationError]:
    # In these JSON Schemas an unescaped final $ means strict end-of-string.
    regex = (
        pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern
    )
    yield from Draft202012Validator.VALIDATORS["pattern"](validator, regex, value, schema)


StrictValidator = validators.extend(Draft202012Validator, {"pattern": _ecma_pattern})


def mixes_clarify(actions: list[dict[str, Any]]) -> bool:
    """ADR 0025: one clarify at most, and only answers beside it. A schema cannot say this."""
    kinds = [action["type"] for action in actions]
    clarifies = kinds.count("clarify")
    return clarifies > 1 or (clarifies == 1 and any(k not in ("clarify", "answer") for k in kinds))


class GeminiProvider:
    def __init__(
        self,
        config: GeminiConfig,
        *,
        schema_path: Path = SCHEMA_PATH,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport
        schema = json.loads(schema_path.read_text())
        Draft202012Validator.check_schema(schema)
        self._validator = StrictValidator(schema)
        self._generation_schema = _generation_schema(schema)
        self._loop = asyncio.new_event_loop()
        # Gunicorn's worker owns one loop. A stuck OS resolver cannot keep a request
        # thread past its deadline while the loop's executor is shutting down.
        self._thread = Thread(target=self._loop.run_forever, name="gemini-io", daemon=True)
        self._thread.start()

    def close(self) -> None:
        async def cancel_pending() -> None:
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        asyncio.run_coroutine_threadsafe(cancel_pending(), self._loop).result()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()
        self._loop.close()

    def parse(
        self,
        message: str,
        context: dict[str, object],
        *,
        history: Sequence[Turn] = (),
        request_id: str | None = None,
    ) -> dict[str, Any]:
        call = asyncio.run_coroutine_threadsafe(
            self._parse(input_steps(message, context, history), request_id), self._loop
        )
        try:
            return call.result(timeout=self._config.timeout_s)
        except TimeoutError:
            call.cancel()
            raise ProviderError("timeout") from None

    async def _parse(
        self, steps: list[dict[str, object]], request_id: str | None
    ) -> dict[str, Any]:
        try:
            async with (
                asyncio.timeout(self._config.timeout_s),
                httpx.AsyncClient(
                    transport=self._transport,
                    trust_env=False,
                    timeout=self._config.timeout_s,
                    follow_redirects=False,
                    headers={"x-goog-api-key": self._config.api_key, "Api-Revision": "2026-05-20"},
                ) as client,
            ):
                response = await client.post(
                    self._config.url,
                    json={
                        "model": self._config.model,
                        "input": steps,
                        "system_instruction": INSTRUCTION,
                        "store": False,
                        "response_format": {
                            "type": "text",
                            "mime_type": "application/json",
                            "schema": self._generation_schema,
                        },
                        "generation_config": {"max_output_tokens": MAX_OUTPUT_TOKENS},
                    },
                )
        except (TimeoutError, httpx.TimeoutException):
            raise ProviderError("timeout") from None
        except httpx.RequestError:
            raise ProviderError("unavailable") from None
        if response.status_code == 429:
            raise ProviderError("rate_limited")
        if not response.is_success:
            raise ProviderError(f"http_{response.status_code // 100}xx")
        try:
            result = response.json(object_pairs_hook=unique_members)
            if isinstance(usage := result.get("usage"), dict):
                counts = [
                    usage.get(field) for field in ("total_input_tokens", "total_output_tokens")
                ]
                if all(type(count) is int and count >= 0 for count in counts):
                    log.info(
                        "gemini request_id=%s input_tokens=%s output_tokens=%s", request_id, *counts
                    )
            if result["status"] != "completed":
                if result["status"] == "requires_action":
                    raise ProviderError("invalid_output")
                raise ProviderError("incomplete")
            text = "".join(
                part["text"]
                for step in result["steps"]
                if step["type"] == "model_output"
                for part in step["content"]
                if part["type"] == "text"
            )
            output = json.loads(text, object_pairs_hook=unique_members)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ProviderError("invalid_output") from None
        if not self._validator.is_valid(output) or mixes_clarify(output["actions"]):
            raise ProviderError("invalid_output")
        return cast(dict[str, Any], output)
