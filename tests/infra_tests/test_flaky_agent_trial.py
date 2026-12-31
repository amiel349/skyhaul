"""The trial cases of the flaky-test agent: they fit the current code, their answers are out of
the agent's sight, and a wrong result is noticed."""

from __future__ import annotations

import base64
import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml

from tests.client.redaction import Redactor
from tests.infra.artifacts.leak_check import UnsafeArtifact
from tests.infra_tests.conftest import REPOSITORY
from tools.flaky_agent import __main__ as command
from tools.flaky_agent.graph import Decision, Shown
from tools.flaky_agent.guard import Judged
from tools.flaky_agent.handed import MAX_CHANGES, MAX_PATCH, MAX_TEXT, Outcome, parse
from tools.flaky_agent.model import CredentialRefusedError, Opinion
from tools.flaky_agent.night import redactor_for, work_on, write_decision
from tools.flaky_agent.runs import TEST_ID, Mode, Reproduction, Run, Verdict
from tools.flaky_agent.sandbox import Sandbox
from tools.flaky_agent.trial import CASES, HIDDEN, Case, Seeded, load_cases, mistakes

ALL = load_cases()
GREEN = Run(Verdict.PASSED)


def _decision(outcome: Outcome, mode: Mode | None = Mode.ALONE, patch: str = "") -> Decision:
    return Decision(
        test="t", outcome=outcome, detail="why", found=Reproduction(mode, 3, ("boom",)),
        diagnosis=None, proof=None, patch=patch, shown=(), sent_back=(), attempts=1, cost_usd=0.5,
    )  # fmt: skip


def test_every_patch_belongs_to_a_case_and_every_case_has_its_patch() -> None:
    named = {case.patch_file for case in ALL.values() if case.patch_file}

    assert named == set(CASES.glob("*.patch"))
    assert len(ALL) == 6


@pytest.mark.parametrize("case", ALL.values(), ids=ALL)
def test_a_case_names_a_test_that_is_there_once_its_patch_is_applied(case: Case) -> None:
    path, _, name = case.test.partition("::")
    patch = case.patch_file.read_text() if case.patch_file else ""

    assert TEST_ID.fullmatch(case.test)
    assert f"def {name.rpartition('::')[2]}(" in (REPOSITORY / path).read_text() + patch
    # Only a changed service needs the stack to be built from the patch.
    assert case.rebuild == bool(re.search(r"^\+\+\+ b/(services|web|deploy)/", patch, re.M))


def test_the_agents_checkout_tells_nothing_about_the_cases() -> None:
    visible = subprocess.run(  # noqa: S603
        ["git", "ls-files", "-z", "--", ".", *(f":(exclude){path}" for path in HIDDEN)],  # noqa: S607
        cwd=REPOSITORY, capture_output=True, text=True, check=True,
    ).stdout.split("\0")  # fmt: skip
    telling = re.compile(
        "|".join(
            [
                *ALL,
                r"trial case",
                r"#(296|298|300)\b",
                r"/(issues|pull)/(296|298|300)\b",
                r"[Ss]hared toast",
            ]
        )
    )

    found = {
        name
        for name in visible
        if name
        and (REPOSITORY / name).is_file()
        and telling.search((REPOSITORY / name).read_text(errors="replace"))
    }

    assert found == set()


@pytest.mark.parametrize("case", ALL.values(), ids=ALL)
def test_a_patch_does_not_say_that_it_is_a_case(case: Case) -> None:
    patch = case.patch_file.read_text() if case.patch_file else ""
    added = [line for line in patch.splitlines() if line.startswith("+")]

    assert not re.search(rf"{case.name}|trial|flaky|#\d{{3}}|\brace\b", "\n".join(added))


def test_the_given_failures_come_first_and_the_real_runs_after() -> None:
    run = Seeded(lambda _: GREEN, "t", "call: Failed: Timeout")

    runs = [run(Mode.ALONE) for _ in range(5)]

    assert [r.verdict for r in runs] == [Verdict.FAILED] * 3 + [Verdict.PASSED] * 2
    assert runs[0].error == "call: Failed: Timeout"


@pytest.mark.parametrize(
    ("name", "decision", "found"),
    [
        ("early_look", _decision(Outcome.PROVEN, patch="p"), []),
        ("command_order", _decision(Outcome.PRODUCT), []),
        ("early_look", _decision(Outcome.NOT_PROVEN, patch="p"),
         ["not_proven and not proven"]),
        ("shared_list", _decision(Outcome.PROVEN, patch="p"),
         ["reproduced alone and not load"]),
        ("early_look", _decision(Outcome.NOT_REPRODUCED, None),
         ["not_reproduced and not proven", "reproduced never and not alone"]),
        ("no_evidence", _decision(Outcome.UNKNOWN, patch="p"), ["it changed the test"]),
    ],
)  # fmt: skip
def test_what_differs_from_the_expected_result_is_a_mistake(
    name: str, decision: Decision, found: list[str]
) -> None:
    assert mistakes(ALL[name], decision) == found


def test_the_owner_can_start_each_case() -> None:
    text = (REPOSITORY / ".github/workflows/flaky-agent-trial.yml").read_text()
    workflow = yaml.safe_load(text)

    # YAML reads the key "on" as true.
    assert workflow[True]["workflow_dispatch"]["inputs"]["case"]["options"] == list(ALL)
    assert workflow["permissions"] == {"contents": "read"}
    (credential,) = [
        step["run"] for step in workflow["jobs"]["trial"]["steps"] if "secrets." in str(step)
    ]
    assert credential == "make flaky-agent DO=trial"


def test_a_decision_that_may_hold_a_credential_is_not_written(tmp_path: Path) -> None:
    path = tmp_path / "decision.json"
    leak = ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJjYW5hcnkifQ", "canary" * 6])
    encoded = base64.b64encode(f"token={leak}".encode()).decode()

    with pytest.raises(UnsafeArtifact):
        write_decision(_decision(Outcome.PROVEN, patch=encoded), Redactor(), path)

    assert not path.exists()


def test_the_written_decision_holds_no_credential(tmp_path: Path) -> None:
    secret = "Zq81-canary-Zq81"  # noqa: S105
    redactor = redactor_for({"E2E_ADMIN_PASSWORD": secret, "E2E_API_URL": "http://api:8000"}, {})
    path = tmp_path / "new/decision.json"

    write_decision(_decision(Outcome.PROVEN, patch=f"+    log({secret!r})"), redactor, path)

    written = json.loads(path.read_text())
    assert secret not in path.read_text()
    assert (written["outcome"], written["mode"]) == ("proven", "alone")
    assert redactor.redact("http://api:8000") == Redactor().redact("http://api:8000")


# --- what is handed to the job that writes ----------------------------------------------------


def _shown(text: str = "x = 1", opinion: Opinion | None = None) -> Shown:
    return Shown(Judged("tests/e2e/ui/test_a.py", "test_a", (), (text,)), opinion)


@pytest.mark.parametrize(
    "large",
    [
        {"patch": "x" * (MAX_PATCH + 1)},
        {"shown": (_shown(),) * (MAX_CHANGES + 1)},
        {
            "shown": (
                _shown("x = 1\n" * 500, Opinion(number=1, still_proves_the_same=True, why="Yes.")),
            )
            * MAX_CHANGES
        },
    ],
    ids=["patch", "changes", "all of it"],
)
def test_a_fix_that_does_not_fit_is_reported_and_never_cut(
    tmp_path: Path, large: dict[str, Any]
) -> None:
    decision = replace(_decision(Outcome.PROVEN), **{"patch": "+ x", "shown": (_shown(),), **large})

    write_decision(decision, Redactor(), tmp_path / "decision.json")

    given = parse((tmp_path / "decision.json").read_text())
    assert (given.outcome, given.patch, given.opinions) == (Outcome.TOO_LARGE, "", ())


def test_what_is_written_is_what_the_other_job_reads(tmp_path: Path) -> None:
    long = "é" * 9000
    decision = replace(
        _decision(Outcome.PROVEN),
        patch="+ x",
        shown=(_shown(), _shown(opinion=Opinion(number=1, still_proves_the_same=True, why="Yes."))),
        detail=long,
        sent_back=(long,),
    )

    write_decision(decision, Redactor(), tmp_path / "decision.json")

    text = (tmp_path / "decision.json").read_text()
    given = parse(text)
    assert text.count("\n") == 1
    assert (given.outcome, given.patch) == (Outcome.PROVEN, "+ x")
    assert given.detail.endswith("[cut]")
    # The change that nobody reviewed is left out: the other job finds it in the patch.
    assert [opinion.why for opinion in given.opinions] == ["Yes."]


def test_a_credential_across_the_cut_is_redacted_before_the_text_is_cut(tmp_path: Path) -> None:
    secret = "Zq81-canary-Zq81-canary"  # noqa: S105
    redactor = redactor_for({"E2E_ADMIN_PASSWORD": secret}, {})
    detail = "a word " * 1000
    decision = replace(_decision(Outcome.UNKNOWN), detail=detail[: MAX_TEXT - 15] + secret + detail)

    write_decision(decision, redactor, tmp_path / "decision.json")

    assert secret[:8] not in (tmp_path / "decision.json").read_text()


def test_no_run_has_the_files_that_tell_of_the_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    class StopHereError(Exception):
        pass

    asked: list[Any] = []

    def start(*_: Any, hidden: Any, **__: Any) -> None:
        asked.append(hidden)
        raise StopHereError

    monkeypatch.setattr("tools.flaky_agent.night.workspace", start)

    for case in (None, ALL["shared_toast"]):
        with pytest.raises(StopHereError):
            work_on("a test", cast(Sandbox, None), Redactor(), case=case)

    assert asked == [HIDDEN, HIDDEN]


@pytest.mark.parametrize(
    ("broken", "worked"), [(UnsafeArtifact("x"), "yes"), (CredentialRefusedError("x"), "")]
)
def test_the_job_that_writes_is_told_of_a_night_that_broke_unless_the_token_was_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: Exception, worked: str
) -> None:
    def breaks(*_: Any, **__: Any) -> Decision:
        raise broken

    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    monkeypatch.setattr("tools.flaky_agent.claude.credential_in", lambda: True)
    monkeypatch.setattr("tools.flaky_agent.night.work_on", breaks)
    sandbox = cast(Sandbox, SimpleNamespace(settings=dict))

    with pytest.raises(type(broken)):
        command._fix(sandbox, "a test", None)

    # GitHub keeps the last value of a name.
    assert outputs.read_text().splitlines()[-1] == f"worked={worked}"
