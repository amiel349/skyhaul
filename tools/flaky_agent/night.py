"""One run of the whole agent on one test: a checkout of its own, the test container, Claude and
the graph, put together. ``trial`` cases differ only in where they start.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, Final

from tests.client.redaction import Redactor
from tests.infra.artifacts.leak_check import LeakCheck
from tests.infra.policy.quarantine import load_quarantine
from tools.e2e_stack import ROOT
from tools.flaky_agent.claude import ClaudeModel
from tools.flaky_agent.graph import Decision, Tools, run_agent
from tools.flaky_agent.handed import (
    MAX_CHANGES,
    MAX_LENGTH,
    MAX_PATCH,
    MAX_TEXT,
    Handed,
    Opinion,
    Outcome,
)
from tools.flaky_agent.model import Model
from tools.flaky_agent.runs import RunOnce, SandboxRuns, static_problems
from tools.flaky_agent.sandbox import Sandbox
from tools.flaky_agent.trial import HIDDEN, Case, Seeded
from tools.flaky_agent.workspace import workspace

DECISION_FILE: Final = ROOT / "e2e-results/flaky-agent/decision.json"
_SECRET_NAMES: Final = ("PASSWORD", "TOKEN", "SECRET", "KEY")

MakeModel = Callable[[Path, Redactor], Model]


def work_on(
    test: str,
    sandbox: Sandbox,
    redactor: Redactor,
    *,
    case: Case | None = None,
    make_model: MakeModel = ClaudeModel,
) -> Decision:
    """The checkout is made from the last commit, so nothing uncommitted is in it."""
    quarantined = load_quarantine(ROOT / "tests/quarantine.yaml", ROOT)
    start = case.patch_file if case else None
    with workspace(ROOT, case=start, hidden=HIDDEN if case else ()) as work, sandbox.network():
        run: RunOnce = SandboxRuns(
            sandbox, test, work.root, frozenset(entry.test for entry in quarantined)
        )
        if case and case.seen:
            run = Seeded(run, test, case.seen)
        tools = Tools(
            model=make_model(work.root, redactor),
            checkout=work,
            run=run,
            static_problems=partial(static_problems, sandbox, work.root),
        )
        return run_agent(test, tools)


def redactor_for(
    sandbox_settings: Mapping[str, str], env: Mapping[str, str] = os.environ
) -> Redactor:
    """Knows the credentials of this machine and of the E2E stack by value."""
    redactor = Redactor()
    for name, value in {**env, **sandbox_settings}.items():
        if any(part in name.upper() for part in _SECRET_NAMES):
            redactor.register(value)
    return redactor


def handed(decision: Decision, redactor: Redactor) -> Handed:
    """The decision without what only the graph needs, cut to the limits of the form. A proven
    fix is handed over whole or not at all: its reader must see every change."""

    def cut(text: str) -> str:
        # Redacted first: half a credential is no longer found.
        text = redactor.redact(text)
        return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + " [cut]"

    found, proof = decision.found, decision.proof
    errors = dict.fromkeys(cut(error) for error in found.errors) if found else {}
    given = Handed(
        test=decision.test,
        outcome=decision.outcome,
        detail=cut(decision.detail),
        explanation=cut(decision.diagnosis.explanation) if decision.diagnosis else "",
        mode=str(found.mode or "") if found else "",
        runs=found.runs if found else 0,
        errors=tuple(errors)[:10],
        green=proof.green if proof else 0,
        also_failed=tuple(cut(name) for name in sorted(proof.others_failed))[:20] if proof else (),
        patch="",
        opinions=(),
        sent_back=tuple(cut(text) for text in decision.sent_back)[:MAX_CHANGES],
        attempts=decision.attempts,
        cost_usd=decision.cost_usd,
    )
    if len(decision.patch) > MAX_PATCH or len(decision.shown) > MAX_CHANGES:
        return _without_the_fix(given)
    opinions = tuple(
        Opinion(
            path=shown.item.path,
            where=cut(shown.item.where),
            removed=tuple(cut(text) for text in shown.item.removed),
            added=tuple(cut(text) for text in shown.item.added),
            still_proves_the_same=shown.opinion.still_proves_the_same,
            why=cut(shown.opinion.why),
        )
        for shown in decision.shown
        if shown.opinion
    )
    return given.model_copy(update={"patch": decision.patch, "opinions": opinions})


def _without_the_fix(given: Handed) -> Handed:
    proven = given.outcome is Outcome.PROVEN
    return given.model_copy(
        update={
            "outcome": Outcome.TOO_LARGE if proven else given.outcome,
            "patch": "",
            "opinions": (),
            "sent_back": (),
        }
    )


def write_decision(decision: Decision, redactor: Redactor, path: Path = DECISION_FILE) -> None:
    """One line of JSON for the job that writes to GitHub. Every text in it is redacted, the
    patch too: a patch that held a credential no longer applies, and must not.
    ``UnsafeArtifact`` if something that looks like a credential is left."""
    given = handed(decision, redactor)
    content = _encoded(given, redactor)
    if len(content) > MAX_LENGTH:
        content = _encoded(_without_the_fix(given), redactor)
    LeakCheck(redactor).require_clean(content, path.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _encoded(given: Handed, redactor: Redactor) -> bytes:
    clean = _clean(given.model_dump(mode="json"), redactor)
    return json.dumps(clean, ensure_ascii=False).encode() + b"\n"


def _clean(value: Any, redactor: Redactor) -> Any:
    match value:
        case str():
            return redactor.redact(value)
        case list():
            return [_clean(item, redactor) for item in value]
        case dict():
            return {name: _clean(item, redactor) for name, item in value.items()}
    return value
