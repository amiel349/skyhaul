"""The order of the agent's work, as a LangGraph graph (docs/architecture/m6-flaky-agent.md).

    reproduce -> diagnose -> fix -> guard -> check -> review -> prove -> propose

Every way back and every limit is an edge out of a node here, and the model is behind
``Model``, so all of it is tested without one. A node returns what it learned; a function
beside it (``_after_...``) picks the edge. Whatever ends the work early sets ``outcome``, and
every edge leads to ``report`` from then on.

The graph decides nothing about GitHub: it ends with a ``Decision``, which another job reads.
"""

from __future__ import annotations

import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from tools.flaky_agent.guard import Judged
from tools.flaky_agent.model import (
    Attempt,
    BudgetSpentError,
    Cause,
    CredentialRefusedError,
    Diagnosis,
    Evidence,
    Limits,
    Model,
    Observation,
    Opinion,
    Reply,
    Review,
    SessionStoppedError,
    UsageLimitReachedError,
    grounded,
)
from tools.flaky_agent.runs import (
    Mode,
    Reproduction,
    Run,
    RunError,
    RunOnce,
    Streak,
    Verdict,
    check,
    prove,
    reproduce,
)

ATTEMPTS: Final = 3
BUDGET_USD: Final = 3.0
TIME_LIMIT_S: Final = 300 * 60.0
"""No new run or session starts after it. The job's own limit is 30 minutes later."""
MAX_STEPS: Final = 40
"""More than the longest way through: 3 attempts with a review each, and the proof."""
MAX_PROBLEM: Final = 4000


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


MAY_REPEAT: Final = frozenset(
    {Outcome.NOT_REPRODUCED, Outcome.USAGE_LIMIT, Outcome.SESSION_FAILED, Outcome.RUNS_BROKEN}
)
"""Says nothing final about the test: another night may try again."""

_OF_CAUSE: Final = {
    Cause.PRODUCT: Outcome.PRODUCT,
    Cause.INFRASTRUCTURE: Outcome.INFRASTRUCTURE,
    Cause.UNKNOWN: Outcome.UNKNOWN,
}


class TimeSpentError(Exception):
    pass


class Checkout(Protocol):
    """``Workspace``, as the graph uses it."""

    def problems(self) -> list[str]: ...
    def judged(self) -> list[Judged]: ...
    def patch(self) -> str: ...
    def reset(self) -> None: ...


@dataclass(frozen=True)
class Tools:
    """All that the graph works with."""

    model: Model
    checkout: Checkout
    run: RunOnce
    static_problems: Callable[[], str | None]
    clock: Callable[[], float] = time.monotonic
    log: Callable[[str], None] = print
    budget_usd: float = BUDGET_USD
    time_limit_s: float = TIME_LIMIT_S


@dataclass(frozen=True)
class Shown:
    """What changed in one function in the final diff, and what the reviewer said of it.
    ``None``: it was changed after the review, or the reviewer left it out."""

    item: Judged
    opinion: Opinion | None


@dataclass(frozen=True)
class Decision:
    test: str
    outcome: Outcome
    detail: str
    found: Reproduction | None
    diagnosis: Diagnosis | None
    proof: Streak | None
    patch: str
    """The proven patch, or the last one that was tried."""
    shown: tuple[Shown, ...]
    sent_back: tuple[str, ...]
    """What the reviewer asked for on the last attempt. ``fix`` answered it, and nobody reviewed
    that answer: the person who merges has to."""
    attempts: int
    cost_usd: float


class State(TypedDict, total=False):
    test: str
    found: Reproduction
    diagnosis: Diagnosis
    attempt: int
    failed: tuple[Attempt, ...]
    """The attempts that did not hold, for the next diagnosis."""
    problem: str | None
    """Why the diff on the checkout does not hold, or ``None`` if it does so far."""
    review: Review | None
    """Of this attempt's diff. A new attempt is a new diff, and gets a review of its own."""
    reviewed: tuple[Judged, ...]
    must_fix: tuple[str, ...]
    """What the reviewer sent back and ``fix`` has not seen yet."""
    ignored: bool
    """``fix`` answered the reviewer by changing nothing."""
    shown: tuple[Shown, ...]
    proof: Streak
    patch: str
    cost_usd: float
    outcome: Outcome
    detail: str
    decision: Decision


class Node(Protocol):
    def __call__(self, state: State) -> dict[str, Any]: ...


@dataclass
class _Nodes:
    tools: Tools
    started: float = field(init=False)

    def __post_init__(self) -> None:
        self.started = self.tools.clock()

    # -- nodes ---------------------------------------------------------------------------------

    def reproduce(self, state: State) -> dict[str, Any]:
        found = reproduce(self._run)
        if found.mode is None:
            detail = f"it failed {len(found.errors)} times in {found.runs} runs"
            return {"found": found, "outcome": Outcome.NOT_REPRODUCED, "detail": detail}
        return {"found": found}

    def diagnose(self, state: State) -> dict[str, Any]:
        evidence = _evidence(state)
        reply = self.tools.model.diagnose(evidence, self._limits(state))
        diagnosis = grounded(reply.value, evidence)
        update = {"diagnosis": diagnosis, **_spent(state, reply)}
        if diagnosis.cause is not Cause.TEST:
            update |= {"outcome": _OF_CAUSE[diagnosis.cause], "detail": diagnosis.explanation}
        return update

    def fix(self, state: State) -> dict[str, Any]:
        """Starts an attempt, or answers the review of the attempt that is on the checkout."""
        must_fix = state.get("must_fix", ())
        update: dict[str, Any] = {"must_fix": (), "problem": None}
        if not must_fix:
            self.tools.checkout.reset()
            update |= {"attempt": state.get("attempt", 0) + 1, "review": None, "reviewed": ()}
        reply = self.tools.model.fix(
            _evidence(state), state["diagnosis"], must_fix, self._limits(state)
        )
        patch = self.tools.checkout.patch()
        ignored = bool(must_fix) and patch == state["patch"]
        return {**update, **_spent(state, reply), "patch": patch, "ignored": ignored}

    def guard(self, state: State) -> dict[str, Any]:
        if state["ignored"]:
            asked = "\n".join(_sent_back(state))
            return self._held_or_failed(state, f"the reviewer's findings changed nothing:\n{asked}")
        return self._held_or_failed(state, "\n".join(self.tools.checkout.problems()) or None)

    def check(self, state: State) -> dict[str, Any]:
        self._in_time()
        if static := self.tools.static_problems():
            return self._held_or_failed(state, f"mypy or a boundary test failed:\n{static}")
        streak = check(self._run, state["found"])
        self._blame_the_fix(streak, state["found"])
        return self._held_or_failed(state, streak.problem)

    def review(self, state: State) -> dict[str, Any]:
        """One round for each attempt: its answer goes to ``fix`` once, and not back here."""
        judged = tuple(self.tools.checkout.judged())
        reply = self.tools.model.review(
            _evidence(state), state["diagnosis"], state["patch"], judged,
            self._limits(state),
        )  # fmt: skip
        return {
            "review": reply.value,
            "reviewed": judged,
            "must_fix": _findings(reply.value),
            **_spent(state, reply),
        }

    def prove(self, state: State) -> dict[str, Any]:
        proof = prove(self._run, state["found"])
        self._blame_the_fix(proof, state["found"])
        if not proof.held:
            detail = proof.problem or ""
            return {"proof": proof, "outcome": Outcome.NOT_PROVEN, "detail": detail}
        return {
            "proof": proof,
            "shown": _shown(state, self.tools.checkout.judged()),
            "outcome": Outcome.PROVEN,
            "detail": f"{proof.green} green runs",
        }

    def decide(self, state: State) -> dict[str, Any]:
        """The end, good or not: ``propose`` and ``report`` differ in name only here. It uses no
        tool, so nothing can go wrong in it."""
        return {
            "decision": Decision(
                test=state["test"],
                outcome=state["outcome"],
                detail=state["detail"],
                found=state.get("found"),
                diagnosis=state.get("diagnosis"),
                proof=state.get("proof"),
                patch=state.get("patch", ""),
                shown=state.get("shown", ()),
                sent_back=_sent_back(state),
                attempts=state.get("attempt", 0),
                cost_usd=state.get("cost_usd", 0.0),
            )
        }

    # -- limits --------------------------------------------------------------------------------

    def limited(self, name: str, node: Node) -> Node:
        """``node``, where a limit that is reached inside it, or an error, becomes an outcome.
        Without a decision nobody would hear of the night, and the next would be the same."""

        def step(state: State) -> dict[str, Any]:
            self.tools.log(f"flaky-agent: {name}")
            try:
                return node(state)
            except TimeSpentError:
                return {"outcome": Outcome.TIME_SPENT, "detail": f"the time ran out in {name}"}
            except SessionStoppedError as stopped:
                outcome, reason = _of_stop(stopped)
                cost = state.get("cost_usd", 0.0) + stopped.cost_usd
                return {"outcome": outcome, "detail": f"{reason} in {name}", "cost_usd": cost}
            except RunError as broken:
                return {"outcome": Outcome.RUNS_BROKEN, "detail": str(broken)}
            except CredentialRefusedError:
                raise
            except Exception as error:
                # Docker, git, or a mistake in this code. An error's text can quote anything, so
                # only its kind and place are kept.
                place = traceback.extract_tb(error.__traceback__)[-1]
                where = f"{Path(place.filename).name}:{place.lineno}"
                self.tools.log(f"flaky-agent: {type(error).__name__} at {where}")
                detail = f"{type(error).__name__} in {name}"
                return {"outcome": Outcome.RUNS_BROKEN, "detail": detail}

        return step

    def _in_time(self) -> float:
        """The seconds left."""
        left = self.tools.time_limit_s - (self.tools.clock() - self.started)
        if left <= 0:
            raise TimeSpentError
        return left

    def _run(self, mode: Mode) -> Run:
        self._in_time()
        return self.tools.run(mode)

    def _blame_the_fix(self, streak: Streak, found: Reproduction) -> None:
        """A streak that ended in broken runs is held against the fix only if the unchanged test
        still runs. The diff is not needed any more, and ``patch`` has it."""
        if streak.broken and found.mode:
            self.tools.checkout.reset()
            if self._run(found.mode).verdict is Verdict.BROKEN:
                raise RunError(f"the unchanged test does not run either: {streak.problem}")

    def _limits(self, state: State) -> Limits:
        seconds = self._in_time()
        left = self.tools.budget_usd - state.get("cost_usd", 0.0)
        if left <= 0:
            raise BudgetSpentError
        return Limits(left, seconds)

    def _held_or_failed(self, state: State, problem: str | None) -> dict[str, Any]:
        if problem is None:
            return {"problem": None}
        attempt = Attempt(state["diagnosis"].explanation, state["patch"], problem[:MAX_PROBLEM])
        update = {"problem": problem, "failed": (*state.get("failed", ()), attempt)}
        if state["attempt"] >= ATTEMPTS:
            update |= {"outcome": Outcome.ATTEMPTS_SPENT, "detail": problem[:MAX_PROBLEM]}
        return update


def _of_stop(stopped: SessionStoppedError) -> tuple[Outcome, str]:
    match stopped:
        case BudgetSpentError():
            return Outcome.BUDGET_SPENT, "the budget ran out"
        case UsageLimitReachedError():
            return Outcome.USAGE_LIMIT, "the subscription's usage limit was reached"
    return Outcome.SESSION_FAILED, f"a session gave no answer ({stopped})"


# -- edges -------------------------------------------------------------------------------------


def _unless_over(following: Callable[[State], str]) -> Callable[[State], str]:
    return lambda state: "report" if "outcome" in state else following(state)


def _after_guard(state: State) -> str:
    return "diagnose" if state["problem"] else "check"


def _after_check(state: State) -> str:
    if state["problem"]:
        return "diagnose"
    return "prove" if state.get("review") else "review"


def _after_review(state: State) -> str:
    return "fix" if state["must_fix"] else "prove"


def _proven(state: State) -> bool:
    return state.get("outcome") is Outcome.PROVEN


def build(tools: Tools) -> Any:
    """The compiled graph. ``run_agent`` runs it; its picture is ``get_graph()``."""
    nodes = _Nodes(tools)
    graph = StateGraph(State)
    for name in ("reproduce", "diagnose", "fix", "guard", "check", "review", "prove"):
        graph.add_node(name, nodes.limited(name, getattr(nodes, name)))
    for name in ("propose", "report"):
        graph.add_node(name, nodes.limited(name, nodes.decide))

    graph.add_edge(START, "reproduce")
    ways: dict[str, tuple[Callable[[State], str], tuple[str, ...]]] = {
        "reproduce": (lambda _: "diagnose", ("diagnose",)),
        "diagnose": (lambda _: "fix", ("fix",)),
        "fix": (lambda _: "guard", ("guard",)),
        "guard": (_after_guard, ("check", "diagnose")),
        "check": (_after_check, ("review", "prove", "diagnose")),
        "review": (_after_review, ("prove", "fix")),
    }
    for name, (following, targets) in ways.items():
        graph.add_conditional_edges(name, _unless_over(following), [*targets, "report"])
    graph.add_conditional_edges(
        "prove", lambda state: "propose" if _proven(state) else "report", ["propose", "report"]
    )
    graph.add_edge("propose", END)
    graph.add_edge("report", END)
    return graph.compile()


def run_agent(test: str, tools: Tools) -> Decision:
    # LangGraph brings LangSmith, which sends every state to an outside service if a variable of
    # the environment says so.
    with tracing_context(enabled=False):
        final = build(tools).invoke({"test": test}, {"recursion_limit": MAX_STEPS})
    decision: Decision = final["decision"]
    return decision


# -- what a node reads -------------------------------------------------------------------------


def _evidence(state: State) -> Evidence:
    found = state["found"]
    # The same error three times is one observation.
    errors = list(dict.fromkeys(found.errors))
    return Evidence(
        test=state["test"],
        mode=str(found.mode),
        runs=found.runs,
        observations=tuple(Observation(f"R{n}", text) for n, text in enumerate(errors, 1)),
        attempts=state.get("failed", ()),
    )


def _spent(state: State, reply: Reply[Any]) -> dict[str, float]:
    return {"cost_usd": state.get("cost_usd", 0.0) + reply.cost_usd}


def _findings(review: Review) -> tuple[str, ...]:
    weaker = (
        f"The test no longer proves the same: {opinion.why}"
        for opinion in review.opinions
        if not opinion.still_proves_the_same
    )
    return (*review.must_fix, *weaker)


def _sent_back(state: State) -> tuple[str, ...]:
    review = state.get("review")
    return _findings(review) if review else ()


def _shown(state: State, final: Sequence[Judged]) -> tuple[Shown, ...]:
    review = state.get("review")
    opinions = {opinion.number: opinion for opinion in review.opinions} if review else {}
    reviewed = {item: opinions.get(n) for n, item in enumerate(state.get("reviewed", ()), 1)}
    return tuple(Shown(item, reviewed.get(item)) for item in final)
