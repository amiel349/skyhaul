"""Score a Copilot eval run per category, apply the done bar and render the summary."""

import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from tests.evals.corpus import CATEGORIES

OVERALL_BAR = 0.9
CATEGORY_BAR = 0.8


@dataclass(frozen=True)
class Result:
    case_id: str
    category: str
    matched: bool
    reason: str


def rate(passed: int, total: int) -> float:
    return round(passed / total, 4)


def category_rates(results: list[Result]) -> dict[str, dict[str, Any]]:
    """Pass rate per category, in the fixed category order, skipping empty categories."""
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for result in results:
        totals[result.category][0] += result.matched
        totals[result.category][1] += 1
    return {
        category: {
            "passed": totals[category][0],
            "total": totals[category][1],
            "rate": rate(*totals[category]),
        }
        for category in CATEGORIES
        if category in totals
    }


def bar(overall: float, categories: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The approved done bar: 90% overall and no category under 80%."""
    below = [name for name, entry in categories.items() if entry["rate"] < CATEGORY_BAR]
    return {
        "overall_min": OVERALL_BAR,
        "category_min": CATEGORY_BAR,
        "categories_below": below,
        "passed": overall >= OVERALL_BAR and not below,
    }


def markdown(report: dict[str, Any]) -> str:
    lines = [f"### Copilot evals ({report['mode']}): {report['status']}", ""]
    if report["accuracy"] is None:
        return "\n".join(
            [
                *lines,
                "Not measured: the quota ran out or most provider calls failed "
                f"({report.get('provider_failures', 0)} provider failures).",
                "",
            ]
        )
    if report["mode"] == "fake":
        lines += ["Harness check only: the fake model replays the expected replies.", ""]
    lines += ["| Category | Passed | Total | Rate |", "|---|---:|---:|---:|"]
    for name, entry in report["categories"].items():
        lines.append(f"| {name} | {entry['passed']} | {entry['total']} | {entry['rate']:.0%} |")
    lines.append(
        f"| **overall** | {report['matched']} | {report['total']} | {report['accuracy']:.0%} |"
    )
    if report.get("provider_failures"):
        lines += ["", f"**{report['provider_failures']} provider failures.** The run is not clean."]
    if report["bar"] is not None:
        verdict = "PASS" if report["bar"]["passed"] else "FAIL"
        below = ", ".join(report["bar"]["categories_below"]) or "none"
        lines += [
            "",
            f"Done bar (90% overall, no category under 80%): **{verdict}**. "
            f"Categories below 80%: {below}. Reported only; it does not fail the job yet.",
        ]
    failed = [case for case in report["cases"] if not case["matched"]]
    if failed:
        lines += ["", "| Case | Result |", "|---|---|"]
        lines += [f"| {case['id']} | {case['result']} |" for case in failed]
    return "\n".join([*lines, ""])


def render(report: dict[str, Any]) -> str:
    return json.dumps(report, separators=(",", ":")) + "\n\n" + markdown(report)
