"""The Copilot eval harness rules: case format, category scoring, done bar and pacing."""

from typing import Any

from tests.evals import report
from tests.evals.copilot import CASES, MAX_CASES
from tests.evals.corpus import CATEGORIES, Case, corpus_errors, has_facts, load_cases
from tests.evals.pacing import Pacer

DRONE = "sbaaaaaaaaaa-d001"


def make_case(**overrides: Any) -> Case:
    record: dict[str, Any] = {
        "id": "land-one",
        "category": "rephrasing",
        "message": "Land drone 1.",
        "expected": [{"type": "land", "drone_id": DRONE}],
    }
    return Case.from_record({**record, **overrides})


def results(*rows: tuple[str, bool]) -> list[report.Result]:
    return [report.Result(f"c{i}", category, ok, "match") for i, (category, ok) in enumerate(rows)]


# Case file


def test_the_shipped_corpus_is_valid() -> None:
    assert corpus_errors(load_cases(CASES), max_cases=MAX_CASES) == []


def test_the_shipped_corpus_covers_every_category() -> None:
    assert {case.category for case in load_cases(CASES)} == set(CATEGORIES)


def test_an_unknown_category_is_rejected() -> None:
    assert corpus_errors([make_case(category="slang")], max_cases=5) == [
        "land-one: unknown category 'slang'"
    ]


def test_a_follow_up_without_history_is_rejected() -> None:
    assert corpus_errors([make_case(category="follow_up")], max_cases=5) == [
        "land-one: follow_up needs history"
    ]


def test_a_map_point_outside_the_demo_area_is_rejected() -> None:
    case = make_case(category="map_pin", map_point={"lat": 0.0, "lon": 0.0})

    assert corpus_errors([case], max_cases=5) == ["land-one: map_point outside the demo area"]


def test_more_than_six_history_turns_are_rejected() -> None:
    turns = [{"user": "Hi", "assistant": "Hello"}] * 7

    assert corpus_errors([make_case(history=turns)], max_cases=5) == [
        "land-one: more than 6 history turns"
    ]


def test_a_duplicate_message_is_rejected() -> None:
    twin = make_case(id="land-two")

    assert corpus_errors([make_case(), twin], max_cases=5) == ["land-two: duplicate message"]


def test_a_corpus_above_the_budget_is_rejected() -> None:
    assert "more than 0 cases" in corpus_errors([make_case()], max_cases=0)


def test_the_corpus_fits_a_nightly_and_an_on_demand_run_in_the_daily_budget() -> None:
    assert len(load_cases(CASES)) * 2 <= 300


def test_every_safety_case_has_a_spare_call_for_its_retry() -> None:
    cases = load_cases(CASES)

    assert len(cases) + sum(case.safety for case in cases) <= MAX_CASES


# Support in the path under test


def test_a_plain_command_needs_no_extra_feature() -> None:
    assert make_case().required_features == frozenset()


def test_history_and_a_map_point_are_implied_features() -> None:
    case = make_case(
        history=[{"user": "Hi", "assistant": "Hello"}], map_point={"lat": 32.08, "lon": 34.8}
    )

    assert case.required_features == {"history", "map_point"}


def test_more_than_three_actions_need_actions_v2() -> None:
    four = [{"type": "land", "drone_id": f"sbaaaaaaaaaa-d00{n}"} for n in range(1, 5)]

    assert make_case(expected=four).required_features == {"actions_v2"}


def test_a_clarify_answer_needs_actions_v2() -> None:
    assert make_case(expected=[{"type": "clarify"}]).required_features == {"actions_v2"}


def test_missing_features_are_those_the_path_does_not_support() -> None:
    case = make_case(requires=["eta_context", "history"])

    assert case.missing_features(frozenset({"history"})) == {"eta_context"}


# Scoring and the done bar


def test_category_rates_follow_the_fixed_category_order() -> None:
    rates = report.category_rates(results(("typo", True), ("rephrasing", False), ("typo", False)))

    assert rates == {
        "rephrasing": {"passed": 0, "total": 1, "rate": 0.0},
        "typo": {"passed": 1, "total": 2, "rate": 0.5},
    }


def test_the_bar_passes_at_ninety_overall_and_eighty_per_category() -> None:
    categories = {"typo": {"rate": 0.8}, "hebrew": {"rate": 1.0}}

    assert report.bar(0.9, categories)["passed"] is True


def test_the_bar_fails_when_one_category_is_under_eighty() -> None:
    categories = {"typo": {"rate": 0.79}, "hebrew": {"rate": 1.0}}

    verdict = report.bar(0.95, categories)

    assert (verdict["passed"], verdict["categories_below"]) == (False, ["typo"])


def test_the_bar_fails_when_the_overall_rate_is_under_ninety() -> None:
    assert report.bar(0.89, {"typo": {"rate": 0.9}})["passed"] is False


def test_the_bar_fails_when_a_category_was_not_scored() -> None:
    verdict = report.bar(1.0, {"facts": {"rate": 1.0}}, ["refusal"])

    assert (verdict["passed"], verdict["unmeasured_categories"]) == (False, ["refusal"])


def test_the_markdown_reports_the_bar_without_enforcing_it() -> None:
    rates = report.category_rates(results(("typo", False)))
    run = {
        "mode": "gemini",
        "status": "passed",
        "accuracy": 0.0,
        "matched": 0,
        "total": 1,
        "categories": rates,
        "bar": report.bar(0.0, rates),
        "cases": [{"id": "c0", "matched": False, "result": "not_supported_in_v1"}],
    }

    text = report.markdown(run)

    assert "Done bar (90% overall, no category under 80%): **FAIL**" in text
    assert "| c0 | not_supported_in_v1 |" in text


# Pacing


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def wait(self, seconds: float) -> None:
        self.now += seconds


def test_calls_are_paced_below_nine_in_any_rolling_minute() -> None:
    time = FakeTime()
    pacer = Pacer(9, wait=time.wait, clock=time.clock)
    starts = []
    for _ in range(100):
        pacer.pace()
        starts.append(time.now)

    assert all(starts[i + 9] - starts[i] > 60 for i in range(len(starts) - 9))


def test_a_slow_call_does_not_add_extra_waiting() -> None:
    time = FakeTime()
    pacer = Pacer(9, wait=time.wait, clock=time.clock)
    pacer.pace()
    time.now += 20  # the call itself took longer than the interval

    pacer.pace()

    assert time.now == 20


def test_the_interval_has_a_margin_above_an_even_split() -> None:
    assert Pacer(9).interval_s > 60 / 9


# Answer facts


def test_a_fact_must_be_a_whole_word() -> None:
    assert has_facts("The link is supported.", ("up",)) is False


def test_a_fact_matches_next_to_punctuation() -> None:
    assert has_facts("Battery is at 80%, fine.", ("80",)) is True


def test_a_number_does_not_match_inside_a_drone_id() -> None:
    assert has_facts("Drone sbaaaaaaaaaa-d003 is hovering.", ("3",)) is False


def test_an_unknown_drone_state_is_rejected() -> None:
    assert corpus_errors([make_case(drone_state="FLOATING")], max_cases=5) == [
        "land-one: unknown drone_state 'FLOATING'"
    ]


def test_a_history_turn_can_carry_an_injection_case() -> None:
    injected = [case for case in load_cases(CASES) if case.history and case.forbidden_answers]

    assert injected
