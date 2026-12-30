"""The order of the flaky-test agent's work: every edge and every limit, with a scripted model."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from tools.flaky_agent.graph import ATTEMPTS, Decision, Outcome, Shown, Tools, build, run_agent
from tools.flaky_agent.guard import Judged
from tools.flaky_agent.model import (
    BudgetSpentError,
    Cause,
    Diagnosis,
    Evidence,
    Opinion,
    Reply,
    Review,
    UsageLimitReachedError,
)
from tools.flaky_agent.runs import CHECK_RUNS, EXTRA_LOAD_RUNS, MIN_PROOF_RUNS, Mode, Run, Verdict

TEST = "tests/e2e/ui/test_alerts.py::TestAlerts::test_one"
GREEN = Run(Verdict.PASSED, ran=frozenset({TEST}))
RED = Run(Verdict.FAILED, "call: boom", ran=frozenset({TEST}))
BROKEN = Run(Verdict.BROKEN, "no results file")
REPRODUCED = [RED] * 3
IN_TEST = Diagnosis(cause=Cause.TEST, explanation="it does not wait", observations=("R1",))
CLEAN = Review(must_fix=(), opinions=())
CHANGED = Judged("tests/e2e/ui/test_alerts.py", "test_one", ("old()",), ("new()",))


@dataclass
class ScriptedModel:
    """Answers from lists, then always with the last answer. Raises an answer that is an error."""

    diagnoses: list[Diagnosis | Exception] = field(default_factory=lambda: [IN_TEST])
    fixes: list[Exception | None] = field(default_factory=lambda: [None])
    reviews: list[Review | Exception] = field(default_factory=lambda: [CLEAN])
    cost_usd: float = 0.1
    calls: list[str] = field(default_factory=list)
    budgets: list[float] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    must_fix: list[tuple[str, ...]] = field(default_factory=list)
    checkout: ScriptedCheckout | None = None

    def diagnose(self, evidence: Evidence, *, budget_usd: float) -> Reply[Diagnosis]:
        self.evidence.append(evidence)
        return self._answer("diagnose", self.diagnoses, budget_usd)

    def fix(
        self,
        evidence: Evidence,
        diagnosis: Diagnosis,
        must_fix: Sequence[str],
        *,
        budget_usd: float,
    ) -> Reply[None]:
        self.must_fix.append(tuple(must_fix))
        if self.checkout:
            self.checkout.edits += 1
        return self._answer("fix", self.fixes, budget_usd)

    def review(
        self, evidence: Evidence, diagnosis: Diagnosis, patch: str, judged: Sequence[Judged],
        *, budget_usd: float,
    ) -> Reply[Review]:  # fmt: skip
        return self._answer("review", self.reviews, budget_usd)

    def _answer(self, name: str, answers: list[Any], budget_usd: float) -> Reply[Any]:
        self.calls.append(name)
        self.budgets.append(budget_usd)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return Reply(answer, self.cost_usd)


@dataclass
class ScriptedCheckout:
    refusals: list[list[str]] = field(default_factory=lambda: [[]])
    shown: list[list[Judged]] = field(default_factory=lambda: [[]])
    edits: int = 0
    resets: int = 0

    def problems(self) -> list[str]:
        return self.refusals.pop(0) if len(self.refusals) > 1 else self.refusals[0]

    def judged(self) -> list[Judged]:
        return self.shown.pop(0) if len(self.shown) > 1 else self.shown[0]

    def patch(self) -> str:
        return f"patch {self.edits}"

    def reset(self) -> None:
        self.resets += 1


@dataclass
class Night:
    """One run of the agent, with everything around the graph scripted."""

    runs: list[Run] = field(default_factory=lambda: [*REPRODUCED, GREEN])
    model: ScriptedModel = field(default_factory=ScriptedModel)
    checkout: ScriptedCheckout = field(default_factory=ScriptedCheckout)
    static: list[str | None] = field(default_factory=lambda: [None])
    budget_usd: float = 3.0
    runs_in_time: int = 1000
    modes: list[Mode] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    now: float = 0.0

    def __post_init__(self) -> None:
        self.model.checkout = self.checkout

    def pass_by(self) -> Decision:
        return run_agent(TEST, self.tools())

    def tools(self) -> Tools:
        return Tools(
            model=self.model,
            checkout=self.checkout,
            run=self._run,
            static_problems=lambda: self.static.pop(0) if len(self.static) > 1 else self.static[0],
            clock=lambda: self.now,
            log=lambda line: self.steps.append(line.removeprefix("flaky-agent: ")),
            budget_usd=self.budget_usd,
            time_limit_s=self.runs_in_time,
        )

    def _run(self, mode: Mode) -> Run:
        self.now += 1
        self.modes.append(mode)
        return self.runs.pop(0) if len(self.runs) > 1 else self.runs[0]


# --- the way through --------------------------------------------------------------------------


def test_a_fix_that_holds_is_proposed() -> None:
    night = Night()

    decision = night.pass_by()

    assert night.steps == ["reproduce", "diagnose", "fix", "guard", "check", "review", "prove"]
    assert (decision.test, decision.outcome) == (TEST, Outcome.PROVEN)
    assert (decision.patch, decision.attempts) == ("patch 1", 1)
    assert decision.cost_usd == pytest.approx(0.3)
    assert decision.proof is not None
    assert decision.proof.held
    after_reproducing = night.modes[3:]
    assert after_reproducing.count(Mode.ALONE) == CHECK_RUNS + MIN_PROOF_RUNS
    assert after_reproducing.count(Mode.LOAD) == EXTRA_LOAD_RUNS


def test_a_test_that_does_not_fail_costs_no_model_call() -> None:
    night = Night(runs=[RED, GREEN])

    decision = night.pass_by()

    assert decision.outcome is Outcome.NOT_REPRODUCED
    assert decision.detail == "it failed 1 times in 90 runs"
    assert night.model.calls == []


# --- the diagnosis ----------------------------------------------------------------------------


@pytest.mark.parametrize("cause", [Cause.PRODUCT, Cause.INFRASTRUCTURE, Cause.UNKNOWN])
def test_a_cause_outside_the_test_is_reported_and_not_fixed(cause: Cause) -> None:
    diagnosis = Diagnosis(cause=cause, explanation="a race in the API", observations=("R1",))
    night = Night(model=ScriptedModel(diagnoses=[diagnosis]))

    decision = night.pass_by()

    assert (decision.outcome, decision.detail) == (Outcome(cause.value), "a race in the API")
    assert night.model.calls == ["diagnose"]


@pytest.mark.parametrize("cited", [(), ("R2",), ("R1", "R9")])
def test_a_diagnosis_that_rests_on_nothing_seen_is_unknown(cited: tuple[str, ...]) -> None:
    made_up = Diagnosis(cause=Cause.TEST, explanation="surely a sleep", observations=cited)
    night = Night(model=ScriptedModel(diagnoses=[made_up]))

    assert night.pass_by().outcome is Outcome.UNKNOWN
    assert night.model.calls == ["diagnose"]


def test_the_model_is_shown_each_different_error_once() -> None:
    other = Run(Verdict.FAILED, "call: other", ran=frozenset({TEST}))
    night = Night(runs=[RED, other, RED, GREEN])

    night.pass_by()

    seen = [(o.id, o.text) for o in night.model.evidence[0].observations]
    assert seen == [("R1", "call: boom"), ("R2", "call: other")]


# --- attempts ---------------------------------------------------------------------------------


def _refused_by_guard(night: Night) -> None:
    night.checkout.refusals = [["it adds a sleep"], []]


def _refused_by_static(night: Night) -> None:
    night.static = ["error: no attribute", None]


def _still_flaky(night: Night) -> None:
    night.runs = [*REPRODUCED, GREEN, RED, GREEN]


@pytest.mark.parametrize(
    ("spoil", "last_step", "problem"),
    [
        (_refused_by_guard, "guard", "it adds a sleep"),
        (_refused_by_static, "check", "mypy or a boundary test failed:\nerror: no attribute"),
        (_still_flaky, "check", "run 2 of 10 (alone): failed: call: boom"),
    ],
)
def test_a_fix_that_does_not_hold_starts_a_new_attempt_that_knows_why(
    spoil: Callable[[Night], None], last_step: str, problem: str
) -> None:
    night = Night()
    spoil(night)

    decision = night.pass_by()

    second = night.steps.index("diagnose", 2)
    assert night.steps[second - 1] == last_step
    (failed,) = night.model.evidence[1].attempts
    assert (failed.patch, failed.problem) == ("patch 1", problem)
    assert night.checkout.resets == 2
    assert (decision.outcome, decision.attempts) == (Outcome.PROVEN, 2)


def test_the_attempts_end_and_the_last_patch_is_kept() -> None:
    night = Night(checkout=ScriptedCheckout(refusals=[["it adds a sleep"]]))

    decision = night.pass_by()

    assert (decision.outcome, decision.attempts) == (Outcome.ATTEMPTS_SPENT, ATTEMPTS)
    assert (decision.detail, decision.patch) == ("it adds a sleep", f"patch {ATTEMPTS}")
    assert night.model.calls == ["diagnose", "fix"] * ATTEMPTS
    assert decision.proof is None


# --- the review -------------------------------------------------------------------------------


def _weaker(number: int = 1) -> Opinion:
    return Opinion(number=number, still_proves_the_same=False, why="any text passes")


@pytest.mark.parametrize(
    ("review", "sent_back"),
    [
        (Review(must_fix=("name it",), opinions=()), ("name it",)),
        (
            Review(must_fix=(), opinions=(_weaker(),)),
            ("The test no longer proves the same: any text passes",),
        ),
    ],
)
def test_what_the_reviewer_finds_is_fixed_once_and_checked_again(
    review: Review, sent_back: tuple[str, ...]
) -> None:
    night = Night(model=ScriptedModel(reviews=[review]))

    decision = night.pass_by()

    assert night.steps[5:] == ["review", "fix", "guard", "check", "prove"]
    assert night.model.must_fix == [(), sent_back]
    # The same attempt: the first fix is kept and corrected.
    assert (night.checkout.resets, decision.attempts) == (1, 1)
    assert (decision.outcome, decision.patch) == (Outcome.PROVEN, "patch 2")


def test_a_new_attempt_after_a_review_gets_a_review_of_its_own() -> None:
    findings = Review(must_fix=("name it",), opinions=())
    night = Night(
        model=ScriptedModel(reviews=[findings, CLEAN]),
        checkout=ScriptedCheckout(refusals=[[], ["it adds a sleep"], []]),
    )

    decision = night.pass_by()

    assert night.model.calls == ["diagnose", "fix", "review", "fix", "diagnose", "fix", "review"]
    assert night.model.must_fix == [(), ("name it",), ()]
    assert (decision.outcome, decision.attempts) == (Outcome.PROVEN, 2)


def test_the_longest_way_through_ends() -> None:
    findings = Review(must_fix=("name it",), opinions=())
    night = Night(
        model=ScriptedModel(reviews=[findings]),
        checkout=ScriptedCheckout(refusals=[[], ["no"], [], ["no"], []]),
    )

    decision = night.pass_by()

    assert (decision.outcome, decision.attempts) == (Outcome.PROVEN, 3)


def test_each_changed_assertion_is_shown_with_the_reviewers_answer() -> None:
    later = Judged(CHANGED.path, "test_one", ("a()",), ("b()",))
    same = Opinion(number=1, still_proves_the_same=True, why="same text")
    review = Review(must_fix=("name it",), opinions=(same,))
    # The second fix kept the first change and made another, which nobody reviewed.
    checkout = ScriptedCheckout(shown=[[CHANGED], [CHANGED, later]])
    night = Night(model=ScriptedModel(reviews=[review]), checkout=checkout)

    assert night.pass_by().shown == (Shown(CHANGED, same), Shown(later, None))


# --- the proof --------------------------------------------------------------------------------


def test_a_proof_that_fails_is_reported_and_never_tried_again() -> None:
    night = Night(runs=[*REPRODUCED, *[GREEN] * (CHECK_RUNS + 7), RED, GREEN])

    decision = night.pass_by()

    assert (decision.outcome, decision.patch) == (Outcome.NOT_PROVEN, "patch 1")
    assert decision.detail == "run 8 of 20 (alone): failed: call: boom"
    assert night.steps.count("prove") == 1
    assert night.steps[-1] == "prove"


# --- limits -----------------------------------------------------------------------------------


@pytest.mark.parametrize("node", ["diagnose", "fix", "review"])
@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (UsageLimitReachedError(), Outcome.USAGE_LIMIT),
        (BudgetSpentError(0.5), Outcome.BUDGET_SPENT),
    ],
)
def test_a_session_that_is_cut_off_ends_the_night(
    node: str, error: Exception, outcome: Outcome
) -> None:
    model = ScriptedModel()
    setattr(model, {"diagnose": "diagnoses", "fix": "fixes", "review": "reviews"}[node], [error])
    night = Night(model=model)

    decision = night.pass_by()

    assert decision.outcome is outcome
    assert night.model.calls[-1] == node
    assert night.steps[-1] == node


def test_what_a_stopped_session_used_is_counted() -> None:
    night = Night(model=ScriptedModel(fixes=[BudgetSpentError(0.5)]))

    assert night.pass_by().cost_usd == pytest.approx(0.6)


def test_each_session_may_use_only_what_the_others_left() -> None:
    night = Night(model=ScriptedModel(cost_usd=1.0), budget_usd=2.0)

    decision = night.pass_by()

    assert night.model.budgets == [2.0, 1.0]
    assert (decision.outcome, decision.cost_usd) == (Outcome.BUDGET_SPENT, 2.0)


@pytest.mark.parametrize(
    ("runs_in_time", "last_step"),
    [(2, "reproduce"), (3, "diagnose"), (3 + 5, "check"), (3 + CHECK_RUNS + 5, "prove")],
)
def test_nothing_starts_after_the_time_limit(runs_in_time: int, last_step: str) -> None:
    night = Night(runs_in_time=runs_in_time)

    decision = night.pass_by()

    assert decision.outcome is Outcome.TIME_SPENT
    assert len(night.modes) == runs_in_time
    assert night.steps[-1] == last_step


def test_a_run_that_says_nothing_ends_the_night_before_a_model_is_asked() -> None:
    night = Night(runs=[BROKEN])

    assert night.pass_by().outcome is Outcome.RUNS_BROKEN
    assert night.model.calls == []


# --- the picture ------------------------------------------------------------------------------


def test_the_graph_has_these_edges_and_no_others() -> None:
    edges = {(edge.source, edge.target) for edge in build(Night().tools()).get_graph().edges}

    assert edges == {
        ("__start__", "reproduce"),
        ("reproduce", "diagnose"),
        ("diagnose", "fix"),
        ("fix", "guard"),
        ("guard", "check"),
        ("guard", "diagnose"),
        ("check", "review"),
        ("check", "prove"),
        ("check", "diagnose"),
        ("review", "fix"),
        ("review", "prove"),
        ("prove", "propose"),
        ("propose", "__end__"),
        ("report", "__end__"),
        *((node, "report") for node in
          ("reproduce", "diagnose", "fix", "guard", "check", "review", "prove")),
    }  # fmt: skip
