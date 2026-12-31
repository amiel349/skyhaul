"""The order of the flaky-test agent's work: every edge and every limit, with a scripted model."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from langsmith import tracing_context
from langsmith.utils import tracing_is_enabled

from tests.client.redaction import Redactor
from tools.flaky_agent.graph import (
    ATTEMPTS,
    Decision,
    Shown,
    Tools,
    build,
    run_agent,
)
from tools.flaky_agent.guard import Judged
from tools.flaky_agent.handed import MAX_TEXT, MAY_REPEAT, Outcome
from tools.flaky_agent.model import (
    BudgetSpentError,
    Cause,
    CredentialRefusedError,
    Diagnosis,
    Evidence,
    Limits,
    Opinion,
    Reply,
    Review,
    SessionFailedError,
    UsageLimitReachedError,
)
from tools.flaky_agent.night import handed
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
    fixes: list[Exception | str] = field(default_factory=lambda: ["it waits now"])
    reviews: list[Review | Exception] = field(default_factory=lambda: [CLEAN])
    cost_usd: float = 0.1
    calls: list[str] = field(default_factory=list)
    limits: list[Limits] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    must_fix: list[tuple[str, ...]] = field(default_factory=list)
    reviewed: list[tuple[str, tuple[Judged, ...]]] = field(default_factory=list)
    ignores_the_review: bool = False
    checkout: ScriptedCheckout | None = None

    def diagnose(self, evidence: Evidence, limits: Limits) -> Reply[Diagnosis]:
        self.evidence.append(evidence)
        return self._answer("diagnose", self.diagnoses, limits)

    def fix(
        self,
        evidence: Evidence,
        diagnosis: Diagnosis,
        must_fix: Sequence[str],
        limits: Limits,
    ) -> Reply[str]:
        self.must_fix.append(tuple(must_fix))
        if self.checkout and not (must_fix and self.ignores_the_review):
            self.checkout.edits += 1
            self.checkout.edited = True
        return self._answer("fix", self.fixes, limits)

    def review(
        self, evidence: Evidence, diagnosis: Diagnosis, patch: str, judged: Sequence[Judged],
        limits: Limits,
    ) -> Reply[Review]:  # fmt: skip
        self.reviewed.append((patch, tuple(judged)))
        return self._answer("review", self.reviews, limits)

    def _answer(self, name: str, answers: list[Any], limits: Limits) -> Reply[Any]:
        self.calls.append(name)
        self.limits.append(limits)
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
    untouched: bool = False
    edited: bool = False

    def problems(self) -> list[str]:
        return self.refusals.pop(0) if len(self.refusals) > 1 else self.refusals[0]

    def judged(self) -> list[Judged]:
        return self.shown.pop(0) if len(self.shown) > 1 else self.shown[0]

    def patch(self) -> str:
        return "" if self.untouched else f"patch {self.edits}"

    def reset(self) -> None:
        self.resets += 1
        self.edited = False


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

    assert night.steps == ["reproduce", "diagnose", "fix", "guard", "check", "review", "prove",
                           "propose"]  # fmt: skip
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

    decision = night.pass_by()

    assert decision.outcome is Outcome.UNKNOWN
    assert night.model.calls == ["diagnose"]
    # A person can still see what was refused.
    assert decision.diagnosis == made_up
    assert all(f'"{name}"' in decision.detail for name in cited)


def test_a_credential_in_a_refused_citation_is_redacted_before_the_cut() -> None:
    credential = "hunter2-hunter2-hunter2"
    redactor = Redactor()
    redactor.register(credential)
    cited = ("y" * (MAX_TEXT - 50) + credential * 5,)
    made_up = Diagnosis(cause=Cause.TEST, explanation="surely a sleep", observations=cited)
    decision = Night(model=ScriptedModel(diagnoses=[made_up])).pass_by()

    given = handed(decision, redactor)

    assert given.detail.endswith("[cut]")
    assert "hunter2" not in given.detail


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
    assert night.checkout.resets == 1
    assert (decision.outcome, decision.attempts) == (Outcome.PROVEN, 2)


def test_the_model_is_told_of_every_failed_attempt_and_how_the_test_failed() -> None:
    refusals = [["it adds a sleep"], ["it adds a retry"], []]
    second = Diagnosis(cause=Cause.TEST, explanation="wrong locator", observations=("R1",))
    night = Night(
        runs=[*[GREEN] * 30, *REPRODUCED, GREEN],
        model=ScriptedModel(diagnoses=[IN_TEST, second]),
        checkout=ScriptedCheckout(refusals=refusals),
    )

    night.pass_by()

    last = night.model.evidence[-1]
    assert (last.mode, last.runs) == ("load", 3)
    assert [(a.explanation, a.patch, a.problem) for a in last.attempts] == [
        ("it does not wait", "patch 1", "it adds a sleep"),
        ("wrong locator", "patch 2", "it adds a retry"),
    ]


def test_a_failed_attempt_is_undone_before_the_next_diagnosis() -> None:
    class Watching(ScriptedModel):
        def diagnose(self, evidence: Evidence, limits: Limits) -> Reply[Diagnosis]:
            seen.append(night.checkout.edited)
            return super().diagnose(evidence, limits)

    seen: list[bool] = []
    night = Night(model=Watching(), checkout=ScriptedCheckout(refusals=[["it adds a sleep"], []]))

    night.pass_by()

    assert seen == [False, False]


def test_an_attempt_that_changed_nothing_says_why() -> None:
    model = ScriptedModel(fixes=["the plan names a method that is not there"])
    refused = ScriptedCheckout(refusals=[["nothing was changed"]], untouched=True)
    night = Night(model=model, checkout=refused)

    decision = night.pass_by()

    told = "nothing was changed\nThe fixing session said: the plan names a method that is not there"
    assert night.model.evidence[1].attempts[0].problem == told
    assert decision.detail == told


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

    assert night.steps[5:] == ["review", "fix", "guard", "check", "prove", "propose"]
    assert night.model.must_fix == [(), sent_back]
    # The same attempt: the first fix is kept and corrected.
    assert (night.checkout.resets, decision.attempts) == (0, 1)
    assert (decision.outcome, decision.patch) == (Outcome.PROVEN, "patch 2")
    assert decision.sent_back == sent_back


def test_a_review_that_changes_nothing_uses_up_the_attempt() -> None:
    findings = Review(must_fix=("the wait hides the bug",), opinions=(_weaker(),))
    night = Night(model=ScriptedModel(reviews=[findings, CLEAN], ignores_the_review=True))

    decision = night.pass_by()

    assert night.steps[5:9] == ["review", "fix", "guard", "diagnose"]
    (failed,) = night.model.evidence[1].attempts
    assert failed.problem == (
        "the reviewer's findings changed nothing:\nthe wait hides the bug\n"
        "The test no longer proves the same: any text passes"
    )
    # The second attempt has a review of its own, which asked for nothing.
    assert (decision.outcome, decision.patch, decision.sent_back) == (Outcome.PROVEN, "patch 2", ())


def test_the_reviewer_gets_the_diff_of_this_attempt_and_what_changed_in_it() -> None:
    later = Judged(CHANGED.path, "test_one", ("a()",), ("b()",))
    night = Night(
        model=ScriptedModel(reviews=[Review(must_fix=("name it",), opinions=()), CLEAN]),
        checkout=ScriptedCheckout(
            refusals=[[], ["it adds a sleep"], []], shown=[[CHANGED], [later]]
        ),
    )

    night.pass_by()

    assert night.model.reviewed == [("patch 1", (CHANGED,)), ("patch 3", (later,))]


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
    assert night.steps[-2:] == ["prove", "report"]


# --- broken runs ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "last_step"),
    [([], "check"), ([GREEN] * CHECK_RUNS, "prove")],
)
def test_runs_that_break_with_and_without_the_fix_end_the_night_and_not_the_entry(
    before: list[Run], last_step: str
) -> None:
    night = Night(runs=[*REPRODUCED, *before, BROKEN])

    decision = night.pass_by()

    assert decision.outcome is Outcome.RUNS_BROKEN
    assert decision.outcome in MAY_REPEAT
    assert night.steps[-2:] == [last_step, "report"]
    assert night.model.calls.count("fix") == 1
    # The run, the same again, and the unchanged test.
    assert len(night.modes) == 3 + len(before) + 3


def test_a_fix_that_breaks_the_runs_is_a_failed_attempt() -> None:
    night = Night(runs=[*REPRODUCED, BROKEN, BROKEN, GREEN])

    decision = night.pass_by()

    (failed,) = night.model.evidence[1].attempts
    assert failed.problem == "run 1 of 10 (alone): broken: no results file"
    # To run the unchanged test, and for the next attempt.
    assert night.checkout.resets == 2
    assert (decision.outcome, decision.attempts) == (Outcome.PROVEN, 2)


def test_a_fix_that_breaks_the_proof_is_not_proven() -> None:
    night = Night(runs=[*REPRODUCED, *[GREEN] * CHECK_RUNS, BROKEN, BROKEN, GREEN])

    decision = night.pass_by()

    assert (decision.outcome, decision.patch) == (Outcome.NOT_PROVEN, "patch 1")


# --- errors -----------------------------------------------------------------------------------


def _raise(*_: object) -> Any:
    raise OSError("secret text")


@pytest.mark.parametrize(
    ("tool", "last_step"),
    [("run", "reproduce"), ("patch", "fix"), ("problems", "guard"), ("static_problems", "check")],
)
def test_an_error_of_docker_or_git_is_reported_and_may_be_tried_again(
    monkeypatch: pytest.MonkeyPatch, tool: str, last_step: str
) -> None:
    night = Night()
    tools = night.tools()
    if tool in ("patch", "problems"):
        monkeypatch.setattr(night.checkout, tool, _raise)
    elif tool == "run":
        tools = replace(tools, run=_raise)
    else:
        tools = replace(tools, static_problems=_raise)

    decision = run_agent(TEST, tools)

    assert (decision.outcome, decision.detail) == (Outcome.RUNS_BROKEN, f"OSError in {last_step}")
    assert not any("secret text" in step for step in night.steps)


def test_only_endings_that_say_nothing_of_the_test_may_repeat() -> None:
    assert {
        Outcome.NOT_REPRODUCED,
        Outcome.USAGE_LIMIT,
        Outcome.SESSION_FAILED,
        Outcome.RUNS_BROKEN,
        Outcome.NOT_HANDED_ON,
    } == MAY_REPEAT


# --- limits -----------------------------------------------------------------------------------


@pytest.mark.parametrize("node", ["diagnose", "fix", "review"])
@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (UsageLimitReachedError(), Outcome.USAGE_LIMIT),
        (BudgetSpentError(0.5), Outcome.BUDGET_SPENT),
        (SessionFailedError(0.5, "no answer"), Outcome.SESSION_FAILED),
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
    assert night.steps[-2:] == [node, "report"]


def test_a_refused_credential_is_no_outcome_and_fails_the_job() -> None:
    night = Night(model=ScriptedModel(diagnoses=[CredentialRefusedError()]))

    with pytest.raises(CredentialRefusedError):
        night.pass_by()


def test_what_a_stopped_session_used_is_counted() -> None:
    night = Night(model=ScriptedModel(fixes=[BudgetSpentError(0.5)]))

    assert night.pass_by().cost_usd == pytest.approx(0.6)


def test_each_session_may_use_only_what_the_others_left() -> None:
    night = Night(model=ScriptedModel(cost_usd=1.0), budget_usd=2.0)

    decision = night.pass_by()

    assert [limits.budget_usd for limits in night.model.limits] == [2.0, 1.0]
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
    assert night.steps[-2:] == [last_step, "report"]


def test_each_session_is_told_how_much_time_is_left() -> None:
    night = Night(runs_in_time=100)

    night.pass_by()

    # A run is one second here: 3 to reproduce, then 10 between the fix and its review.
    assert [limits.seconds for limits in night.model.limits] == [97, 97, 87]


def test_no_static_check_starts_after_the_time_limit() -> None:
    night = Night(runs_in_time=4)
    checked: list[str] = []

    def problems() -> list[str]:
        night.now = 4
        return []

    night.checkout.problems = problems  # type: ignore[method-assign]
    tools = replace(night.tools(), static_problems=lambda: checked.append("static"))

    assert run_agent(TEST, tools).outcome is Outcome.TIME_SPENT
    assert checked == []


def test_a_run_that_says_nothing_ends_the_night_before_a_model_is_asked() -> None:
    night = Night(runs=[BROKEN])

    assert night.pass_by().outcome is Outcome.RUNS_BROKEN
    assert night.model.calls == []


def test_nothing_is_traced_to_an_outside_service() -> None:
    night = Night()
    traced: list[object] = []
    tools = replace(night.tools(), static_problems=lambda: traced.append(tracing_is_enabled()))

    with tracing_context(enabled=True):
        run_agent(TEST, tools)

    assert traced == [False]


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
