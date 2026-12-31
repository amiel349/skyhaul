"""Every text the agent writes to GitHub. The model's words, error messages and code stand in
fenced blocks only, where GitHub makes no link, no mention and no HTML of them. The fence is
longer than any run of backticks inside it."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from tests.infra.policy.quarantine import QuarantineEntry
from tools.flaky_agent.guard import Judged
from tools.flaky_agent.handed import MAY_REPEAT, Handed, Opinion, Outcome
from tools.flaky_agent.records import NIGHTS, record

MAX_BODY: Final = 60_000
"""GitHub takes 65,536 characters."""
CUT: Final = "\n[cut: too long]"
_ENDED: Final = {
    Outcome.PROVEN: "The fix is proven.",
    Outcome.NOT_REPRODUCED: "The test did not fail often enough to work on.",
    Outcome.PRODUCT: "The cause is in the product and not in the test. The test stays in "
    "quarantine and nothing was changed.",
    Outcome.INFRASTRUCTURE: "The cause is in the test framework or the machine, which the agent "
    "may not change.",
    Outcome.UNKNOWN: "What the runs showed does not settle the cause.",
    Outcome.ATTEMPTS_SPENT: "No attempt at a fix held.",
    Outcome.NOT_PROVEN: "The fix passed the first check and failed in the proof. It is not tried "
    "again, because a second proof would double the luck.",
    Outcome.BUDGET_SPENT: "The budget of one night ran out.",
    Outcome.TIME_SPENT: "The time of one night ran out.",
    Outcome.USAGE_LIMIT: "The usage limit of the Claude subscription ran out.",
    Outcome.SESSION_FAILED: "A session with Claude ended without an answer.",
    Outcome.RUNS_BROKEN: "The runs broke and say nothing about the test.",
    Outcome.TOO_LARGE: "The fix is proven, and too large to be handed on.",
    Outcome.NOT_HANDED_ON: "The night ended without a result that could be used. The log of the "
    "run says where it stopped.",
}
_AGAIN: Final = f"\nIt tries again, on at most {NIGHTS} nights that end like this.\n"
_LIMITS: Final = (6000, 1000, 100)
"""How much of a text of the model or of an error a pull request holds, tried in this order."""


class TooLongError(Exception):
    """Not every change fits into one pull request text."""


def fenced(text: str, language: str = "text", limit: int = _LIMITS[0]) -> str:
    text = text if len(text) <= limit else text[:limit] + CUT
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.strip(chr(10))}\n{fence}\n"


def short_name(test: str) -> str:
    return test.partition("[")[0].rpartition("::")[2]


def title(test: str, changes: Iterable[Judged]) -> str:
    changed = " (assertions changed)" if any(change.checks for change in changes) else ""
    return f"test: fix flaky {short_name(test)}{changed}"


def commit_message(title: str) -> str:
    return f"{title}\n\nTakes it out of quarantine. By the flaky-test agent.\n"


def pull_request_body(
    handed: Handed, changes: Sequence[Judged], issue: int | None, run_url: str
) -> str:
    """Every change is in it, whole. What else is long is shortened first."""
    for limit in _LIMITS:
        body = _body(handed, changes, issue, run_url, limit)
        if len(body) <= MAX_BODY:
            return body
    raise TooLongError


def _body(
    handed: Handed, changes: Sequence[Judged], issue: int | None, run_url: str, limit: int
) -> str:
    opinions = {(o.path, o.where, o.removed, o.added): o for o in handed.opinions}
    first = sorted(changes, key=lambda change: not change.checks)
    parts = [
        f"The flaky-test agent's fix for `{handed.test}`, which leaves quarantine with it.",
        f" See #{issue}.\n" if issue else "\n",
        "\n## Does the test still prove the same?\n\n"
        "No code can answer this. Every changed statement, the checks first:\n",
        *(_change(c, opinions.get((c.path, c.where, c.removed, c.added)), limit) for c in first),
    ]
    if handed.sent_back:
        parts.append(
            "\n**The reviewing session asked for this, the fix was changed after it, and nobody "
            "reviewed that change:**\n\n" + fenced("\n\n".join(handed.sent_back), limit=limit)
        )
    parts += [
        "\n## Why it was flaky\n\n",
        fenced(handed.explanation, limit=limit),
        "\n## The proof\n\n",
        f"- It failed 3 times in {handed.runs} runs {_beside(handed)}.\n",
        f"- With the fix, {handed.green} runs in a row passed.\n",
        *(f"- Another test failed in the proof: `{_plain(n)}`\n" for n in handed.also_failed),
        f"- Attempts: {handed.attempts}. Claude: {handed.cost_usd:.2f} USD at API prices. "
        f"[The run]({run_url})\n",
        "\nThe failures before the fix:\n\n",
        *(fenced(error, limit=min(limit, 1000)) for error in handed.errors[:3]),
        "\n## Before merging\n\n"
        "- **CI waits for approval.** The workflow runs of a pull request opened with a "
        'workflow\'s own token do not start by themselves: select "Approve workflows to run".\n'
        "- Only a person merges it. If you close it, the agent does not try this entry again "
        "until the entry changes.\n",
    ]
    return "".join(parts)


def not_handed_on(entry: QuarantineEntry, run_url: str) -> str:
    """The comment of a night whose decision cannot be used. Nothing of the decision is in it."""
    outcome = Outcome.NOT_HANDED_ON
    return (
        f"{record(entry, outcome)}\n**Flaky-test agent:** {_ENDED[outcome]} "
        f"[The run]({run_url})\n{_AGAIN}"
    )


def report(handed: Handed, entry: QuarantineEntry, run_url: str, opened: str | None) -> str:
    """The comment on the entry's issue. Every night that worked on an entry leaves one."""
    parts = [record(entry, handed.outcome), "\n", f"**Flaky-test agent:** {_ENDED[handed.outcome]}"]
    if opened:
        return _whole([*parts, f" {opened} [The run]({run_url})\n"])
    parts.append(f" `{handed.test}`, [the run]({run_url}).\n")
    if handed.outcome in MAY_REPEAT:
        parts.append(_AGAIN)
    else:
        parts.append("\nIt does not try this entry again until the entry changes.\n")
    if handed.runs and handed.mode:
        parts.append(f"\nThe test failed 3 times in {handed.runs} runs {_beside(handed)}.\n")
    tried = "The last change that was tried, not proven"
    if handed.outcome is Outcome.TOO_LARGE:
        tried = "The proven fix"
    for heading, text, language in (
        ("What Claude says of the cause", handed.explanation, "text"),
        ("How it ended", "" if handed.detail == handed.explanation else handed.detail, "text"),
        (tried, handed.patch, "diff"),
    ):
        if text:
            parts.append(f"\n{heading}:\n\n{fenced(text, language, limit=20_000)}")
    if handed.errors:
        parts.append("\nThe failures:\n\n")
        parts += [fenced(error, limit=1000) for error in handed.errors[:3]]
    return _whole(parts)


def _beside(handed: Handed) -> str:
    return "beside the whole suite" if handed.mode == "load" else "alone"


def _change(change: Judged, opinion: Opinion | None, limit: int) -> str:
    lines = [*(f"- {t}" for t in _lines(change.removed)), *(f"+ {t}" for t in _lines(change.added))]
    if opinion is None:
        answer = "**No reviewer saw it as it is now.**\n"
    elif opinion.still_proves_the_same:
        answer = "The reviewing session: it still proves the same.\n"
    else:
        answer = "**The reviewing session: it no longer proves the same.**\n"
    why = f"\n{fenced(opinion.why, limit=limit)}" if opinion and opinion.why else ""
    kind = " (checks)" if change.checks else ""
    name = f"`{_plain(f'{change.path} {change.where}')}`{kind}"
    return f"\n{name}\n\n{fenced(chr(10).join(lines), 'diff', limit=MAX_BODY)}\n{answer}{why}"


def _plain(name: str) -> str:
    """For a code span: a name that holds more than names do is not shown as it is."""
    return re.sub(r"[^\w./:<>\[\] -]", "?", name)


def _lines(texts: Iterable[str]) -> list[str]:
    return [line for text in texts for line in text.splitlines()]


def _whole(parts: Iterable[str]) -> str:
    """Cut between parts, never inside a fence."""
    body = ""
    for part in parts:
        if len(body) + len(part) > MAX_BODY:
            return body + CUT + "\n"
        body += part
    return body
