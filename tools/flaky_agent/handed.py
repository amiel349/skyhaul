"""What the job that worked on a test hands to the job that writes to GitHub, and nothing else.

The reader takes it as untrusted: a strict form with limits. This module imports no LangGraph,
no SDK and no test code, because the job that writes installs none of them.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_LENGTH: Final = 120_000
"""One environment variable, in bytes, which is how a job gets it."""
MAX_PATCH: Final = 40_000
MAX_CHANGES: Final = 100
MAX_TEXT: Final = 4000
"""What the writer keeps of a text. The reader takes a little more, because to redact a text can
make it longer."""


class HandedError(Exception):
    """Not in the form that is expected. Never quotes it."""


class Outcome(StrEnum):
    PROVEN = "proven"
    NOT_REPRODUCED = "not_reproduced"
    PRODUCT = "product"
    INFRASTRUCTURE = "infrastructure"
    UNKNOWN = "unknown"
    ATTEMPTS_SPENT = "attempts_spent"
    NOT_PROVEN = "not_proven"
    BUDGET_SPENT = "budget_spent"
    TIME_SPENT = "time_spent"
    USAGE_LIMIT = "usage_limit"
    SESSION_FAILED = "session_failed"
    RUNS_BROKEN = "runs_broken"
    TOO_LARGE = "too_large"
    NOT_HANDED_ON = "not_handed_on"


MAY_REPEAT: Final = frozenset(
    {
        Outcome.NOT_REPRODUCED,
        Outcome.USAGE_LIMIT,
        Outcome.SESSION_FAILED,
        Outcome.RUNS_BROKEN,
        Outcome.NOT_HANDED_ON,
    }
)
"""Says nothing final about the test: another night may try again."""

_Text = Annotated[str, Field(max_length=5000)]
_Count = Annotated[int, Field(ge=0, le=1000)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Opinion(_Strict):
    """What the reviewer said of the change in one place. The writer finds the changes in the
    patch, and takes from here only the answer to one that is exactly the same."""

    path: _Text
    where: _Text
    removed: tuple[_Text, ...] = Field(max_length=200)
    added: tuple[_Text, ...] = Field(max_length=200)
    still_proves_the_same: bool
    why: _Text


class Handed(_Strict):
    test: Annotated[str, Field(max_length=400)]
    # By value, as JSON has it.
    outcome: Annotated[Outcome, Field(strict=False)]
    detail: _Text
    explanation: _Text
    """The diagnosis, or nothing if there was none."""
    mode: Annotated[str, Field(pattern="^(alone|load|)$")]
    runs: _Count
    """Until the third failure."""
    errors: tuple[_Text, ...] = Field(max_length=10)
    green: _Count
    """The runs of the proof that passed."""
    also_failed: tuple[_Text, ...] = Field(max_length=20)
    """Other tests that failed during the proof."""
    patch: Annotated[str, Field(max_length=MAX_PATCH + 5000)]
    opinions: tuple[Opinion, ...] = Field(max_length=MAX_CHANGES)
    sent_back: tuple[_Text, ...] = Field(max_length=100)
    attempts: _Count
    cost_usd: Annotated[float, Field(ge=0, le=100, strict=False)]


def parse(text: str) -> Handed:
    if len(text.encode()) > MAX_LENGTH:
        raise HandedError("the decision is too large")
    try:
        return Handed.model_validate_json(text)
    except ValidationError:
        raise HandedError("the decision is not in the expected form") from None
