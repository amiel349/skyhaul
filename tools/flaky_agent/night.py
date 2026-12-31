"""One run of the whole agent on one test: a checkout of its own, the test container, Claude and
the graph, put together. ``trial`` cases differ only in where they start.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, Final

from pydantic import TypeAdapter

from tests.client.redaction import Redactor
from tests.infra.artifacts.leak_check import LeakCheck
from tests.infra.policy.quarantine import load_quarantine
from tools.e2e_stack import ROOT
from tools.flaky_agent.claude import ClaudeModel
from tools.flaky_agent.graph import Decision, Tools, run_agent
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


def write_decision(decision: Decision, redactor: Redactor, path: Path = DECISION_FILE) -> None:
    """For the job that writes to GitHub. Every text in it is redacted, the patch too: a patch
    that held a credential no longer applies, and must not. ``UnsafeArtifact`` if something that
    looks like a credential is left."""
    plain = TypeAdapter(Decision).dump_python(decision, mode="json")
    path.parent.mkdir(parents=True, exist_ok=True)
    content = TypeAdapter(Any).dump_json(_clean(plain, redactor), indent=2)
    LeakCheck(redactor).require_clean(content, path.name)
    path.write_bytes(content)


def _clean(value: Any, redactor: Redactor) -> Any:
    match value:
        case str():
            return redactor.redact(value)
        case list():
            return [_clean(item, redactor) for item in value]
        case dict():
            return {name: _clean(item, redactor) for name, item in value.items()}
    return value
