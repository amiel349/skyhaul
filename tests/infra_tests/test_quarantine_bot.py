"""The rules of the weekly quarantine bot, one behaviour each, against a fake GitHub and a
real git checkout. No network."""

from __future__ import annotations

import datetime
import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pytest

from tests.infra.policy.quarantine import QuarantineEntry, QuarantineState, load_quarantine
from tests.infra_tests.quarantine_bot_support import (
    BRANCH,
    CASE_A,
    CASE_B,
    EMPTY,
    FORK_ID,
    NAME,
    NOW,
    ONE,
    REPOSITORY_ID,
    TWO,
    Scene,
    entries,
    entry,
    results,
    zipped,
)
from tools.quarantine_bot import delivery, evidence
from tools.quarantine_bot.editor import NewEntry, SkipMove, edit
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.invariant import InvariantViolation, check

ISSUE = f"https://github.com/{NAME}/issues/7"


def _loaded(scene: Scene, content: str) -> dict[str, QuarantineEntry]:
    candidate = scene.checkout.root / "candidate.yaml"
    candidate.write_text(content)
    loaded = {e.test: e for e in load_quarantine(candidate, scene.checkout.root)}
    candidate.unlink()
    return loaded


# --- the two rules -------------------------------------------------------------------------


def test_a_test_flaky_in_3_runs_is_added_and_a_consistently_failing_one_only_gets_an_issue(
    tmp_path: Path,
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky", TWO: "failed", CASE_A: "flaky"}, 1, 2)
    scene.github.tested({ONE: "flaky", TWO: "failed", CASE_A: "passed"}, 3)

    scene.run()

    added = _loaded(scene, scene.proposed)
    assert [(e.test, e.state) for e in added.values()] == [(ONE, QuarantineState.FLAKY)]
    assert f"https://github.com/{NAME}/actions/runs/3" in added[ONE].links
    assert scene.proposed.startswith(EMPTY.removesuffix(" []\n") + "\n  - test: ")
    flaky_issue, failing_issue = scene.github.issues
    assert added[ONE].links[0] == flaky_issue.html_url
    assert f"Issue: {flaky_issue.html_url}" in scene.github.pr_texts[0]
    assert failing_issue.title.endswith(TWO)
    assert f"issue of a failing test: {failing_issue.html_url}" in scene.log
    assert scene.github.writes == [
        "create_issue",
        "create_issue",
        "create_branch",
        "update_file",
        "create_pull_request",
    ]
    assert scene.github.branches == {BRANCH: scene.checkout.head}
    # GitHub holds the workflow runs of such a pull request until a person approves them.
    for text in (scene.github.pr_texts[0], "\n".join(scene.log)):
        assert '"Approve workflows to run"' in text
        assert "reopen" not in text


def test_a_flaky_entry_that_failed_in_3_runs_of_the_flaky_job_is_skipped_with_an_issue(
    tmp_path: Path,
) -> None:
    before = entries(entry(ONE), entry(TWO)) + "# the end\n"
    scene = Scene(tmp_path, before)
    scene.github.tested({ONE: "failed", TWO: "failed"}, 1, 2, run_set="flaky")
    scene.github.tested({ONE: "failed", TWO: "flaky"}, 3, run_set="flaky")

    scene.run()

    issue = f"https://github.com/{NAME}/issues/40"
    # Only the state and one link differ: every other character is as the person wrote it.
    expected = before.replace("state: flaky  #", "state: skip  #", 1).replace(
        f"      - https://example.com/why\n  - test: {TWO}",
        f"      - https://example.com/why\n      - {issue}\n  - test: {TWO}",
    )
    assert scene.proposed == expected
    assert _loaded(scene, scene.proposed)[ONE].issue == issue
    assert scene.github.writes[0] == "create_issue"
    assert issue in scene.github.pr_texts[0]


def test_one_run_counts_once_whatever_its_attempts_and_cases(tmp_path: Path) -> None:
    whole = CASE_A.partition("[")[0]
    scene = Scene(tmp_path, entries(entry(whole)))
    scene.github.run(1, event="push")
    for attempt in (1, 2, 3):
        scene.github.upload(1, results({ONE: "flaky"}), attempt=attempt)
    scene.github.tested({CASE_A: "failed", CASE_B: "failed"}, 2, run_set="flaky")
    scene.github.tested({CASE_A: "failed"}, 3, run_set="flaky")

    log = scene.run()

    assert f"{ONE}: flaky in 1 run(s) of main" in log
    assert f"{whole}: failed in 2 run(s) of the flaky job" in log
    assert scene.github.writes == []


def test_a_rerun_does_not_replace_the_results_a_run_already_had(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2)
    scene.github.run(3)
    scene.github.upload(3, results({ONE: "failed"}), attempt=1)
    scene.github.upload(3, results({ONE: "flaky"}), attempt=2)

    assert "flaky in 2 run(s)" in scene.run()
    assert scene.github.writes == []


# --- only add, or flaky -> skip ------------------------------------------------------------


BEFORE = entries(entry(ONE), entry(TWO, "skip", ISSUE))


@pytest.mark.parametrize(
    "after",
    [
        entries(entry(ONE)),
        entries(entry(ONE), entry(TWO, "flaky", ISSUE)),
        entries(entry(TWO, "skip", ISSUE), entry(ONE)),
        BEFORE.replace("now and then", "always", 1),
        BEFORE.replace("2026-11-01", "2026-12-01", 1),
        BEFORE.replace("https://example.com/why", ISSUE),
        entries(
            entry(ONE, "skip", "https://example.com/why", "https://evil.example/x"),
            entry(TWO, "skip", ISSUE),
        ),
        BEFORE + entry(CASE_A, "skip", ISSUE),
        BEFORE + entry(ONE),
        BEFORE.replace("# Quarantined tests.\n", ""),
        BEFORE.replace("  # by a person", "", 1),
        BEFORE + "other: 1\n",
    ],
    ids=[
        "removal",
        "skip-to-flaky",
        "reorder",
        "reason",
        "date",
        "link-replaced",
        "foreign-link",
        "new-skip",
        "listed-twice",
        "comment-removed",
        "inline-comment-removed",
        "another-key",
    ],
)
def test_the_invariant_refuses_every_other_change(after: str) -> None:
    with pytest.raises(InvariantViolation):
        check(BEFORE, after, repository=NAME)


def test_a_bug_in_the_code_that_edits_the_file_writes_nothing_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = Scene(tmp_path, entries(entry(ONE), entry(TWO, "skip", ISSUE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")

    def removes_an_entry(
        text: str, additions: Collection[NewEntry], moves: Collection[SkipMove]
    ) -> str:
        return edit(text, additions, moves).split(f"  - test: {TWO}")[0]

    monkeypatch.setattr(delivery, "edit", removes_an_entry)

    with pytest.raises(BotError, match="an entry was removed"):
        scene.run()

    assert scene.github.writes == []


@pytest.mark.parametrize(
    "quarantine",
    [
        EMPTY.replace("entries: []", "entries: []  # nothing yet"),
        entries(entry(TWO)) + "\n# a note at the end\n",
        f"entries:\n- {{test: '{TWO}', state: flaky, date: 2026-11-01, reason: x,\n"
        "   links: ['https://example.com/a',\n     ]}  # flow style\n",
    ],
    ids=["empty-with-comment", "trailing-comment", "flow-style"],
)
def test_the_editor_keeps_the_layout_a_person_chose(tmp_path: Path, quarantine: str) -> None:
    scene = Scene(tmp_path, quarantine)
    addition = NewEntry(ONE, "2026-12-07", "Flaky.", ("https://example.com/run",))
    moves = [SkipMove(TWO, ISSUE)] if TWO in quarantine else []

    edited = edit(quarantine, [addition], moves)

    check(quarantine, edited, repository=NAME)
    loaded = _loaded(scene, edited)
    assert loaded[ONE].state is QuarantineState.FLAKY
    assert not moves or loaded[TWO].issue == ISSUE


# --- a person's decision sticks ------------------------------------------------------------


def test_after_a_person_removes_an_entry_only_newer_code_counts(tmp_path: Path) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    listed = scene.checkout.head
    removed = scene.checkout.commit(EMPTY)
    scene.checkout.commit()
    # Runs 1 to 3 tested the code before the removal. Whenever they finished, or were run
    # again, their commit does not hold it. Runs 4 and 5 do.
    scene.github.tested({ONE: "flaky"}, 1, 2, 3, head_sha=listed)
    scene.github.tested({ONE: "flaky"}, 4, head_sha=removed)
    scene.github.tested({ONE: "flaky"}, 5)

    assert f"{ONE}: flaky in 2 run(s) of main" in scene.run()
    assert scene.github.writes == []

    scene.github.tested({ONE: "flaky"}, 6)

    assert "(flaky in 3 runs; newest: 6, 5, 4; needs an issue)" in scene.run()


def test_a_change_to_an_entry_restarts_the_count_towards_skip(tmp_path: Path) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    before_the_change = scene.checkout.head
    scene.checkout.commit(entries(entry(ONE).replace("now and then", "after the fix")))
    scene.github.tested({ONE: "failed"}, 1, 2, run_set="flaky", head_sha=before_the_change)
    scene.github.tested({ONE: "failed"}, 3, 4, run_set="flaky")

    assert "failed in 2 run(s) of the flaky job" in scene.run()
    assert scene.github.writes == []


def test_a_change_of_a_cases_own_entry_restarts_it_under_an_entry_for_all_cases(
    tmp_path: Path,
) -> None:
    whole = CASE_A.partition("[")[0]
    scene = Scene(tmp_path, entries(entry(whole), entry(CASE_A)))
    with_the_case_entry = scene.checkout.head
    scene.checkout.commit(entries(entry(whole)))  # a person releases the case
    scene.github.tested({CASE_A: "failed"}, 1, 2, 3, run_set="flaky", head_sha=with_the_case_entry)
    scene.github.tested({CASE_B: "failed"}, 4, 5, run_set="flaky")

    assert f"{whole}: failed in 2 run(s) of the flaky job" in scene.run()
    assert scene.github.writes == []


def test_after_an_unreadable_version_of_the_file_only_newer_code_counts(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    before_the_gap = scene.checkout.head
    # What happened to any entry in here cannot be told. The date does not exist.
    scene.checkout.commit(entries(entry(ONE).replace("2026-11-01", "2026-13-01")))
    in_the_gap = scene.checkout.head
    scene.checkout.commit(EMPTY)
    scene.github.tested({ONE: "flaky"}, 1, 2, head_sha=before_the_gap)
    scene.github.tested({ONE: "flaky"}, 3, head_sha=in_the_gap)
    scene.github.tested({ONE: "flaky", TWO: "flaky"}, 4, 5)

    log = scene.run()

    assert f"{ONE}: flaky in 2 run(s) of main" in log
    assert scene.github.writes == []


@pytest.mark.parametrize(("problem", "message"), [("shallow", "shallow"), ("stale", "not the tip")])
def test_a_checkout_that_could_miss_a_decision_is_refused(
    tmp_path: Path, problem: str, message: str
) -> None:
    scene = Scene(tmp_path / "main")
    scene.checkout.commit()
    if problem == "shallow":
        origin = scene.checkout.root.as_uri()
        scene.checkout.git("clone", "--quiet", "--depth=1", origin, str(tmp_path / "clone"))
        scene.checkout.root = tmp_path / "clone"
    else:
        scene.github.branch_tip = lambda branch: "f" * 40  # type: ignore[method-assign]

    with pytest.raises(BotError, match=message):
        scene.run()

    assert scene.github.writes == []


# --- trusted runs, untrusted content -------------------------------------------------------


@pytest.mark.parametrize(
    "run",
    [
        {"event": "pull_request"},
        {"event": "pull_request_target"},
        {"head_repository": {"id": FORK_ID}},
        {"head_repository": None},
        {"repository": {"id": FORK_ID}},
        {"head_branch": "feat/x"},
        {"path": ".github/workflows/other.yml"},
        {"status": "in_progress", "conclusion": None},
        {"head_sha": "a" * 40},
        {"created_at": NOW - datetime.timedelta(days=8)},
    ],
    ids=str,
)
def test_only_finished_trusted_runs_of_main_from_the_window_count(
    tmp_path: Path, run: dict[str, object]
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2)
    scene.github.tested({ONE: "flaky"}, 3, **run)  # type: ignore[arg-type]

    assert "flaky in 2 run(s)" in scene.run()
    assert len(scene.github.downloaded) == 2
    assert scene.github.writes == []


def test_a_canary_artifact_is_never_read(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.run(1)
    scene.github.upload(1, results({ONE: "flaky"}), name="e2e-canary-results-attempt-1")

    scene.run()

    assert scene.github.downloaded == []


def _hostile(kind: str) -> tuple[dict[str, object] | bytes, bytes | None]:
    """(the results, or the whole archive in their place)."""
    good = results({ONE: "flaky"})
    changed: dict[str, dict[str, object]] = {
        "unknown-version": {"schema_version": 2},
        "version-as-text": {"schema_version": "1"},
        "extra-field": {"HOSTILE": "@someone"},
        "wrong-type": {"retries_enabled": "yes"},  # only strict parsing refuses it
        "other-run-set": {"run_set": "flaky"},
        "interrupted": {"exit_status": 2},
    }
    archives = {
        "not-a-zip": b"HOSTILE",
        "other-member": zipped({"../main.json": b"HOSTILE"}),
        "too-many-entries": zipped({f"{n}.json": b"" for n in range(9)} | {"main.json": b""}),
        "zip-bomb": zipped({"main.json": b" " * (evidence.MAX_JSON_BYTES + 1)}),
        "large-download": b"x" * (evidence.MAX_ZIP_BYTES + 1),
    }
    if kind in changed:
        return good | changed[kind], None
    if kind in archives:
        return good, archives[kind]
    return {"not-json": b"HOSTILE", "too-deep": b"[" * 100_000}[kind], None


@pytest.mark.parametrize(
    "kind",
    [
        "unknown-version",
        "version-as-text",
        "extra-field",
        "wrong-type",
        "other-run-set",
        "interrupted",
        "not-a-zip",
        "other-member",
        "too-many-entries",
        "zip-bomb",
        "large-download",
        "not-json",
        "too-deep",
    ],
)
def test_a_bad_artifact_is_ignored_and_reported_without_quoting_it(
    tmp_path: Path, kind: str
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2)
    scene.github.run(3)
    content, archive = _hostile(kind)
    scene.github.upload(3, content, archive=archive)

    log = scene.run()

    assert "run 3, main results of attempt 1: ignored, " in log
    assert "flaky in 2 run(s)" in log
    assert "HOSTILE" not in log
    assert "someone" not in log


def test_only_ids_of_collected_tests_get_anywhere_and_no_error_text_does(tmp_path: Path) -> None:
    # The case in "[...]" is not checked by the quarantine loader: only collection knows it.
    forged = [f"{ONE}[@someone see https://evil.example]", f"{ONE}_gone", "@someone"]
    odd = f"{ONE}[@real-case]"
    scene = Scene(tmp_path)
    scene.github.tested({t: "flaky" for t in [*forged, odd, TWO]}, 1, 2, 3)

    log = scene.run(known=[ONE, TWO, odd])

    assert "ignored 4 main result(s)" in log
    assert list(_loaded(scene, scene.proposed)) == [TWO]
    for text in ("@", "evil.example", "ERROR-TEXT", "_gone"):
        assert text not in scene.everything_written


def test_missing_and_expired_results_are_reported_and_the_rest_still_counts(
    tmp_path: Path,
) -> None:
    scene = Scene(tmp_path)
    scene.github.run(1, conclusion="failure")
    scene.github.run(2)
    scene.github.upload(2, results({ONE: "flaky"}), expired=True)
    scene.github.tested({ONE: "flaky"}, 3, 4, 5)

    log = scene.run()

    assert "run 1: no usable main results (the run ended as failure)" in log
    assert "run 2, main results of attempt 1: expired" in log
    assert "(flaky in 3 runs; newest: 5, 4, 3; needs an issue)" in log


@pytest.mark.parametrize("call", ["workflow_runs", "artifacts", "download_artifact"])
def test_evidence_that_cannot_be_read_fails_the_run_and_changes_nothing(
    tmp_path: Path, call: str
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2, 3)
    scene.github.failing = call

    with pytest.raises(BotError, match="HTTP 502"):
        scene.run()

    assert scene.github.writes == []


# --- delivery ------------------------------------------------------------------------------


def test_with_a_bot_pull_request_open_nothing_is_read_or_written(tmp_path: Path) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")
    # Whoever opened it: after a failed run, a person opens it from the bot's branch.
    scene.github.open_pull_request("bot/e2e-quarantine-1-1")

    log = scene.run()

    assert "pull request #5 from bot/e2e-quarantine-1-1 into main is already open" in log
    assert (scene.github.writes, scene.github.downloaded) == ([], [])


@pytest.mark.parametrize(
    ("branch", "repository", "base"),
    [
        ("bot/e2e-quarantine-1-1", FORK_ID, "main"),
        ("bot/e2e-quarantine-1-1", REPOSITORY_ID, "feat/x"),
        ("bot/e2e-quarantine-fix", REPOSITORY_ID, "main"),
        ("bot/e2e-quarantine-1-1-by-hand", REPOSITORY_ID, "main"),
        ("bot/e2e-quarantine-1", REPOSITORY_ID, "main"),
    ],
    ids=["fork", "other-base", "other-name", "longer-name", "shorter-name"],
)
def test_only_a_pull_request_of_the_bots_exact_branch_into_main_stops_the_bot(
    tmp_path: Path, branch: str, repository: int, base: str
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2, 3)
    scene.github.open_pull_request(branch, repository, base)

    scene.run()

    assert "create_pull_request" in scene.github.writes


@pytest.mark.parametrize("state", ["open", "closed"])
def test_the_bots_earlier_issue_is_used_again_open_or_closed(tmp_path: Path, state: str) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")
    scene.github.add_issue(9, f"Skipped E2E test: {ONE}_other")
    # Renamed by a person; the marker still tells whose it is.
    scene.github.add_issue(8, "Renamed", state, f"<!-- quarantine-bot test={ONE} -->\n")

    scene.run()

    assert "create_issue" not in scene.github.writes
    assert _loaded(scene, scene.proposed)[ONE].issue == f"https://github.com/{NAME}/issues/8"
    assert ("(closed: reopen it" in scene.github.pr_texts[0]) is (state == "closed")


def test_an_entry_that_has_an_issue_gets_no_second_one(tmp_path: Path) -> None:
    scene = Scene(tmp_path, entries(entry(ONE, "flaky", ISSUE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")
    scene.github.add_issue(7, "A person's issue")

    scene.run()

    assert scene.github.writes == ["create_branch", "update_file", "create_pull_request"]
    assert _loaded(scene, scene.proposed)[ONE].links == (ISSUE,)


@pytest.mark.parametrize("state", ["open", "closed"])
def test_the_pull_request_says_when_the_issue_an_entry_links_to_is_closed(
    tmp_path: Path, state: str
) -> None:
    scene = Scene(tmp_path, entries(entry(ONE, "flaky", "https://example.com/why", ISSUE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")
    scene.github.add_issue(7, "A person's issue", state)

    scene.run()

    assert f"Issue: {ISSUE}" in scene.github.pr_texts[0]
    assert ("(closed: reopen it" in scene.github.pr_texts[0]) is (state == "closed")


def test_a_linked_issue_that_cannot_be_read_fails_before_anything_is_written(
    tmp_path: Path,
) -> None:
    # The first move needs a new issue: it is not opened before the second one's is read.
    scene = Scene(tmp_path, entries(entry(ONE), entry(TWO, "flaky", ISSUE)))
    scene.github.tested({ONE: "failed", TWO: "failed"}, 1, 2, 3, run_set="flaky")
    scene.github.failing = "issue"

    with pytest.raises(BotError, match="HTTP 502"):
        scene.run()

    assert scene.github.writes == []


# Finding 6
@pytest.mark.parametrize(
    ("happened", "lookup_fails", "said"),
    [
        ("opened", False, None),
        ("not opened", False, "NO PULL REQUEST WAS OPENED"),
        ("opened", True, "THE OUTCOME IS UNKNOWN"),
    ],
    ids=["found", "not-found", "unknown"],
)
def test_a_lost_answer_to_the_pull_request_is_settled_by_looking_it_up(
    tmp_path: Path, happened: str, lookup_fails: bool, said: str | None
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2, 3)
    scene.github.lose_pull_request_answer = happened
    scene.github.failing = "pull_requests_for" if lookup_fails else None

    if said is None:
        assert f"opened https://github.com/{NAME}/pull/5" in scene.run()
        return
    with pytest.raises(BotError, match=said) as failed:
        scene.run()
    assert BRANCH in str(failed.value)
    assert ("NO PULL REQUEST" in str(failed.value)) is not lookup_fails


def test_a_refused_pull_request_fails_clearly_and_the_next_run_recovers(tmp_path: Path) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")
    scene.github.refuse_pull_requests = True

    with pytest.raises(BotError) as refused:
        scene.run()

    message = str(refused.value)
    assert "NO PULL REQUEST WAS OPENED" in message
    assert '"Allow GitHub Actions to create and approve pull requests" is off' in message
    assert BRANCH in message

    scene.github.refuse_pull_requests = False
    scene.run(branch="bot/e2e-quarantine-901-1")

    assert scene.github.writes.count("create_issue") == 1
    assert scene.github.writes[-1] == "create_pull_request"


def test_a_dry_run_prints_the_decision_and_writes_nothing(tmp_path: Path) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    scene.github.tested({ONE: "failed"}, 1, 2, 3, run_set="flaky")
    scene.github.tested({TWO: "flaky"}, 4, 5, 6)

    log = scene.run(dry_run=True)

    assert (
        f"DECISION main -> flaky: {TWO} (flaky in 3 runs; newest: 6, 5, 4; needs an issue)" in log
    )
    skipped = "(failed in 3 runs; newest: 3, 2, 1; needs an issue)"
    assert f"DECISION flaky -> skip: {ONE} {skipped}" in log
    assert "+    state: skip  # by a person" in log
    assert scene.github.writes == []
    assert scene.checkout.git("status", "--porcelain") == ""


# --- issues --------------------------------------------------------------------------------


def test_a_test_failing_in_3_runs_gets_one_issue_and_the_file_stays(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "failed"}, 1, 2, 3)

    scene.run()
    scene.run()

    assert scene.github.writes == ["create_issue"]
    (issue,) = scene.github.issues
    assert "does not quarantine it" in (issue.body or "")
    assert "ERROR-TEXT" not in scene.everything_written


def test_the_skip_of_an_added_entry_keeps_the_issue_it_was_added_with(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2, 3)
    scene.run()
    scene.checkout.commit(scene.proposed)
    scene.github.pull_requests.clear()
    scene.github.committed.clear()
    scene.github.branches.clear()
    scene.github.tested({ONE: "failed"}, 4, 5, 6, run_set="flaky")

    scene.run()

    assert scene.github.writes.count("create_issue") == 1
    assert _loaded(scene, scene.proposed)[ONE].state is QuarantineState.SKIP


@pytest.mark.parametrize(("days_ago", "opened"), [(1, 0), (30, 1)])
def test_a_closed_issue_stops_a_new_one_only_while_its_runs_still_count(
    tmp_path: Path, days_ago: int, opened: int
) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "failed"}, 1, 2, 3)
    scene.github.add_issue(
        8,
        f"E2E test to investigate: {ONE}",
        "closed",
        closed_at=NOW - datetime.timedelta(days=days_ago),
    )

    scene.run()

    assert scene.github.writes.count("create_issue") == opened


def test_a_dry_run_names_the_issue_of_a_failing_test_and_opens_none(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "failed"}, 1, 2, 3)

    log = scene.run(dry_run=True)

    assert f"DECISION issue only: {ONE} (failed in 3 runs of main" in log
    assert scene.github.writes == []


def test_failing_tests_past_the_cap_get_their_issues_in_the_next_run(tmp_path: Path) -> None:
    cases = [f"{CASE_A.partition('[')[0]}[{n:02}]" for n in range(23)]
    scene = Scene(tmp_path)
    scene.github.tested({case: "failed" for case in cases}, 1, 2, 3)

    scene.run(known=cases)
    assert len(scene.github.issues) == 20
    scene.run(known=cases)

    assert len(scene.github.issues) == 23


def test_a_test_at_both_thresholds_gets_one_issue(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "flaky"}, 1, 2, 3)
    scene.github.tested({ONE: "failed"}, 4, 5, 6)

    scene.run()

    assert scene.github.writes.count("create_issue") == 1


def test_a_dry_run_names_the_issue_a_failing_test_already_has(tmp_path: Path) -> None:
    scene = Scene(tmp_path)
    scene.github.tested({ONE: "failed"}, 1, 2, 3)
    scene.github.add_issue(8, f"E2E test to investigate: {ONE}")

    assert "keeps issue #8" in scene.run(dry_run=True)


# --- between the job that decides and the job that writes ------------------------------------


def _decided(scene: Scene) -> dict[str, Any]:
    """An honest decision with one addition and one move, as the writer receives it."""
    scene.github.tested({TWO: "flaky"}, 1, 2, 3)
    scene.github.tested({ONE: "failed"}, 4, 5, 6, run_set="flaky")
    decided = scene.decide()
    assert decided is not None
    loaded: dict[str, Any] = json.loads(decided)
    return loaded


def _forged(kind: str, honest: dict[str, Any]) -> str:
    added, moved = honest["additions"][0], honest["moves"][0]
    changes: dict[str, dict[str, Any]] = {
        "free-text": {"additions": [added | {"reason": "FORGED @someone"}]},
        "own-links": {"moves": [moved | {"links": ["https://evil.example/FORGED"]}]},
        "mention-in-id": {"additions": [added | {"test": f"{TWO}[@FORGED]"}]},
        "other-folder": {"additions": [added | {"test": "tests/infra_tests/x.py::test_x"}]},
        "run-as-text": {"additions": [added | {"runs": ["FORGED"]}]},
        "too-many-runs": {"additions": [added | {"runs": list(range(1, 7))}]},
        "huge-count": {"additions": [added | {"run_count": 10**9}]},
        "too-many-changes": {"additions": [added | {"test": f"{TWO}[{n}]"} for n in range(21)]},
        "no-change": {"additions": [], "moves": []},
        "failing-but-listed": {"failing": [moved]},
        "other-version": {"version": 2},
        "ref-as-base": {"base_sha": "refs/pull/1/head"},
        "move-without-entry": {"moves": [moved | {"test": CASE_A}]},
        "adds-a-listed-test": {"additions": [added | {"test": ONE}], "moves": []},
        "unknown-test": {"additions": [added | {"test": f"{TWO}_gone"}]},
    }
    if kind == "too-long":
        return json.dumps(honest) + " " * 64_000
    if kind == "not-json":
        return "FORGED"
    return json.dumps(honest | changes[kind])


@pytest.mark.parametrize(
    "kind",
    [
        "free-text",
        "own-links",
        "mention-in-id",
        "other-folder",
        "run-as-text",
        "too-many-runs",
        "huge-count",
        "too-many-changes",
        "no-change",
        "failing-but-listed",
        "other-version",
        "ref-as-base",
        "move-without-entry",
        "adds-a-listed-test",
        "unknown-test",
        "too-long",
        "not-json",
    ],
)
def test_the_writer_takes_the_decision_as_untrusted_and_writes_nothing_of_a_forged_one(
    tmp_path: Path, kind: str
) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    forged = _forged(kind, _decided(scene))

    with pytest.raises(BotError) as refused:
        scene.propose(forged)

    assert "FORGED" not in str(refused.value)
    assert scene.github.writes == []


def test_the_writer_refuses_a_checkout_that_is_not_the_base_of_the_decision(
    tmp_path: Path,
) -> None:
    scene = Scene(tmp_path, entries(entry(ONE)))
    honest = _decided(scene)
    scene.checkout.commit()  # main moved between the two jobs

    with pytest.raises(BotError, match="not the commit the decision was made for"):
        scene.propose(json.dumps(honest))

    assert scene.github.writes == []


def test_a_decision_is_bounded_and_the_rest_waits_for_a_later_run(tmp_path: Path) -> None:
    cases = [f"{CASE_A.partition('[')[0]}[{n:02}]" for n in range(23)]
    scene = Scene(tmp_path)
    scene.github.tested({case: "flaky" for case in cases}, *range(1, 9))

    decided = scene.decide(known=cases)

    assert decided is not None
    assert "\n" not in decided
    additions = json.loads(decided)["additions"]
    assert len(additions) == 20
    assert (additions[0]["runs"], additions[0]["run_count"]) == ([8, 7, 6, 5, 4], 8)
    assert "3 more change(s) wait" in "\n".join(scene.log)
