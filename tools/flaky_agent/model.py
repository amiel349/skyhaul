"""What the graph asks a model, and the only answers it takes.

``Model`` is the seam: the graph's tests script it, and the Claude sessions implement it. The
model's words are data. They choose between the branches below and end up, escaped, in a pull
request or a report; no field is ever run, used as a path or put into a command.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from tools.flaky_agent.guard import Judged

Text = Annotated[str, Field(min_length=1, max_length=2000)]


class SessionStoppedError(Exception):
    """A session ended without an answer. Carries what it used."""

    def __init__(self, cost_usd: float = 0.0, detail: str = "") -> None:
        super().__init__(detail)
        self.cost_usd = cost_usd


class UsageLimitReachedError(SessionStoppedError):
    """The subscription has nothing left for now. Another night may work."""


class BudgetSpentError(SessionStoppedError):
    """This run may not use more."""


class SessionFailedError(SessionStoppedError):
    """The service was down, or the model gave no answer in the form that was asked."""


class CredentialRefusedError(Exception):
    """The credential is wrong, ended or was revoked, or the model does not exist. Not an outcome
    of the graph: it fails the job, so that a person sees it."""


class Cause(StrEnum):
    TEST = "test"
    PRODUCT = "product"
    INFRASTRUCTURE = "infrastructure"
    UNKNOWN = "unknown"


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Diagnosis(_Answer):
    cause: Cause
    explanation: Text
    """Why the test fails, or what is missing to know."""
    observations: tuple[str, ...] = Field(max_length=20)
    """The ids of the observations it rests on."""
    plan: str = Field(default="", max_length=3000)
    """The edit, for the session that makes it. Empty if the cause is not the test."""


class Opinion(_Answer):
    """The reviewer on the changes of one function, class body or module."""

    number: int
    """Its place in the list the reviewer was given, from 1."""
    still_proves_the_same: bool
    why: Text


class Review(_Answer):
    must_fix: tuple[Text, ...] = Field(max_length=10)
    opinions: tuple[Opinion, ...] = Field(max_length=100)


@dataclass(frozen=True)
class Observation:
    """Something this run saw itself. Its text is untrusted: a test wrote it."""

    id: str
    text: str


@dataclass(frozen=True)
class Attempt:
    """An earlier try that did not hold."""

    explanation: str
    plan: str
    patch: str
    problem: str


@dataclass(frozen=True)
class Evidence:
    test: str
    mode: str
    runs: int
    observations: tuple[Observation, ...]
    attempts: tuple[Attempt, ...]


@dataclass(frozen=True)
class Limits:
    """What one session may use."""

    budget_usd: float
    seconds: float


@dataclass(frozen=True)
class Reply[T]:
    value: T
    cost_usd: float


class Model(Protocol):
    """Each call is one session, inside ``limits``. ``fix`` edits the checkout and answers with its
    last words; the others only read it."""

    def diagnose(self, evidence: Evidence, limits: Limits) -> Reply[Diagnosis]: ...

    def fix(
        self,
        evidence: Evidence,
        diagnosis: Diagnosis,
        must_fix: Sequence[str],
        limits: Limits,
    ) -> Reply[str]: ...

    def review(
        self, evidence: Evidence, diagnosis: Diagnosis, patch: str, judged: Sequence[Judged],
        limits: Limits,
    ) -> Reply[Review]: ...  # fmt: skip


def diagnosis_schema(evidence: Evidence) -> dict[str, Any]:
    """The form of a diagnosis, which takes only the ids of this evidence."""
    schema = Diagnosis.model_json_schema()
    ids = [observation.id for observation in evidence.observations]
    schema["properties"]["observations"] |= {"items": {"enum": ids}, "minItems": 1}
    schema["required"] = [*schema["required"], "plan"]
    return schema


def refusal(diagnosis: Diagnosis, evidence: Evidence) -> str | None:
    """Why the diagnosis is not taken, if it rests on nothing or on something nobody saw. Whole:
    who hands it on redacts it before it is cut."""
    seen = [observation.id for observation in evidence.observations]
    cited = diagnosis.observations
    if diagnosis.cause is Cause.UNKNOWN or (cited and set(cited) <= set(seen)):
        return None
    names = ", ".join(f'"{name}"' for name in cited) or "nothing"
    return (
        f"Refused: the diagnosis ({diagnosis.cause}) cited {names}. "
        f"What was seen: {', '.join(seen)}."
    )
