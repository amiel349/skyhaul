"""What the flaky-test agent writes to GitHub, and which entry it takes: with a throwaway checkout
and a GitHub in memory. Nothing here runs a model or a test."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from tests.infra.artifacts.leak_check import UnsafeArtifact
from tests.infra.policy.quarantine import QuarantineEntry, load_quarantine
from tests.infra_tests.conftest import REPOSITORY
from tools.flaky_agent.github import AgentGitHub, GitHub
from tools.flaky_agent.handed import MAX_LENGTH, Handed, HandedError, Opinion, Outcome, parse
from tools.flaky_agent.pick import choose, look_again
from tools.flaky_agent.propose import propose
from tools.flaky_agent.records import NIGHTS, issue_title, key, pick, record
from tools.flaky_agent.release import without
from tools.flaky_agent.texts import MAX_BODY, fenced
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import (
    GitHubError,
    Issue,
    PullRequest,
    PullRequestsNotAllowed,
    Repository,
)

NAME = "example/skyhaul"
FILE = "tests/e2e/api/test_a.py"
ONE, TWO = f"{FILE}::test_one", f"{FILE}::test_two"
SOURCE = """def test_one() -> None:
    assert 1 == 1


def test_two() -> None:
    assert 2 == 2
"""
FIXED = SOURCE.replace("1 == 1", "1 + 0 == 1")
HEADER = "# Quarantined tests.\n#  - test: an example\n"
RUN_URL = f"https://github.com/{NAME}/actions/runs/9"


def _entry(
    test: str, date: str = "2026-12-01", link: str = "issues/7", state: str = "flaky"
) -> str:
    return (
        f"  - test: {test}\n    state: {state}  # by a person\n    date: {date}\n"
        f"    reason: Fails now and then.\n    links:\n      - https://github.com/{NAME}/{link}\n"
    )


BOTH = f"{HEADER}entries:\n{_entry(ONE)}  # about the second\n{_entry(TWO, '2026-11-01')}"


@dataclass
class FakeGitHub:
    """Records every write, in order."""

    issues: list[Issue] = field(default_factory=list)
    comments: dict[int, list[str]] = field(default_factory=dict)
    pull_requests: list[PullRequest] = field(default_factory=list)
    writes: list[tuple[str, Any]] = field(default_factory=list)
    refuses: Exception | None = None

    def repository(self) -> Repository:
        return Repository(id=1, full_name=NAME, default_branch="main")

    def open_pull_requests(self) -> list[PullRequest]:
        return self.pull_requests

    def bot_issues(self) -> list[Issue]:
        return self.issues

    def bot_comments(self, issue: int) -> list[str]:
        return self.comments.get(issue, [])

    def create_issue(self, title: str, body: str) -> Issue:
        self.writes.append(("issue", (title, body)))
        return _issue(40, title, body)

    def comment(self, issue: int, body: str) -> None:
        self.writes.append(("comment", (issue, body)))

    def create_commit(self, files: Mapping[str, str], *, parent: str, message: str) -> str:
        self.writes.append(("commit", (dict(files), parent, message)))
        return "c" * 40

    def create_branch(self, branch: str, *, sha: str) -> None:
        self.writes.append(("branch", (branch, sha)))

    def create_pull_request(self, *, title: str, head: str, base: str, body: str) -> PullRequest:
        if self.refuses:
            raise self.refuses
        self.writes.append(("pull request", (title, head, base, body)))
        return _pull_request(head, number=50)

    def written(self, kind: str) -> Any:
        (found,) = [value for name, value in self.writes if name == kind]
        return found


def _issue(number: int, title: str, body: str = "") -> Issue:
    url = f"https://github.com/{NAME}/issues/{number}"
    return Issue(id=number, number=number, html_url=url, state="open", title=title, body=body)


def _pull_request(ref: str, number: int = 5, repository: int = 1) -> PullRequest:
    return PullRequest.model_validate(
        {
            "number": number,
            "html_url": f"https://github.com/{NAME}/pull/{number}",
            "head": {"ref": ref, "repo": {"id": repository}},
            "base": {"ref": "main"},
        }
    )


def _git(root: Path, *arguments: str) -> str:
    identity = ("-c", "user.name=t", "-c", "user.email=t@localhost")
    return subprocess.run(  # noqa: S603
        ["git", *identity, *arguments],  # noqa: S607
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    (root / FILE).parent.mkdir(parents=True)
    (root / FILE).write_text(SOURCE)
    (root / "tests/quarantine.yaml").write_text(BOTH)
    _git(tmp_path, "init", "--quiet", str(root))
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "one")
    return root


def _patch(root: Path, content: str = FIXED, file: str = FILE) -> str:
    before = (root / file).read_text()
    (root / file).write_text(content)
    patch = _git(root, "diff")
    (root / file).write_text(before)
    return patch


def _opinion(**changed: Any) -> Opinion:
    given = {
        "path": FILE, "where": "test_one", "removed": ("    assert 1 == 1",),
        "added": ("    assert 1 + 0 == 1",), "still_proves_the_same": True, "why": "The same sum.",
    }  # fmt: skip
    return Opinion.model_validate({**given, **changed})


def _handed(**changed: Any) -> str:
    given: dict[str, Any] = {
        "test": ONE, "outcome": Outcome.PROVEN, "detail": "", "explanation": "It races.",
        "mode": "load", "runs": 9, "errors": ("AssertionError",), "green": 21, "also_failed": (),
        "patch": "", "opinions": (_opinion(),), "sent_back": (), "attempts": 1, "cost_usd": 0.5,
    }  # fmt: skip
    return Handed(**{**given, **changed}).model_dump_json()


def _propose(github: FakeGitHub, root: Path, encoded: str, test: str = ONE) -> list[str]:
    lines: list[str] = []
    propose(github, root, encoded, test=test, run="9-1", run_url=RUN_URL, log=lines.append)
    return lines


def _entries(root: Path) -> tuple[QuarantineEntry, ...]:
    return load_quarantine(root / "tests/quarantine.yaml", root)


# --- a proven fix -----------------------------------------------------------------------------


def test_a_proven_fix_becomes_one_commit_that_also_releases_the_test(root: Path) -> None:
    github = FakeGitHub()
    entry, _ = _entries(root)
    head = _git(root, "rev-parse", "HEAD").strip()

    _propose(github, root, _handed(patch=_patch(root)))

    assert [kind for kind, _ in github.writes] == ["commit", "branch", "pull request", "comment"]
    files, parent, _ = github.written("commit")
    assert parent == head
    assert files == {
        FILE: FIXED,
        "tests/quarantine.yaml": f"{HEADER}entries:\n  # about the second\n"
        f"{_entry(TWO, '2026-11-01')}",
    }
    assert github.written("branch") == (f"bot/flaky-agent-{key(entry)}-9-1", "c" * 40)
    title, branch, base, body = github.written("pull request")
    assert (title, base) == ("test: fix flaky test_one (assertions changed)", "main")
    assert branch == f"bot/flaky-agent-{key(entry)}-9-1"
    assert "See #7" in body
    issue, comment = github.written("comment")
    assert issue == 7
    assert record(entry, Outcome.PROVEN) in comment
    assert "Pull request #50" in comment


def test_the_pull_request_shows_what_a_person_must_judge(root: Path) -> None:
    source = SOURCE.replace("def test_one() -> None:\n", "def test_one() -> None:\n    x = 1\n")
    (root / FILE).write_text(source + "\n\ndef _three() -> int:\n    return 3\n")
    _git(root, "commit", "--quiet", "-am", "two")
    fixed = (root / FILE).read_text().replace("return 3", "return 4").replace("1 == 1", "1 < 2")
    weaker = _opinion(added=("    assert 1 < 2",), still_proves_the_same=False, why="Nothing.")
    github = FakeGitHub()

    _propose(
        github, root,
        _handed(patch=_patch(root, fixed), opinions=(weaker,), sent_back=("Wait for the event.",),
                also_failed=(TWO,)),
    )  # fmt: skip

    body = github.written("pull request")[3]
    assert body.index("-     assert 1 == 1\n+     assert 1 < 2") < body.index(
        "-     return 3\n+     return 4"
    )
    assert "no longer proves the same" in body
    assert "Nothing." in body
    assert body.count("No reviewer saw it") == 1
    assert "nobody reviewed that change" in body.replace("\n", " ")
    assert "Wait for the event." in body
    assert f"Another test failed in the proof: `{TWO}`" in body
    assert "9 runs beside the whole suite" in body
    assert "21 runs in a row" in body


@pytest.mark.parametrize(
    "opinions",
    [(), (_opinion(added=("    assert 1 + 0 == 1  ",)),), (_opinion(where="test_two"),)],
    ids=["none", "of another change", "of another place"],
)
def test_the_changes_are_read_from_the_patch_and_not_from_the_decision(
    root: Path, opinions: tuple[Opinion, ...]
) -> None:
    github = FakeGitHub()

    _propose(github, root, _handed(patch=_patch(root), opinions=opinions))

    title, _, _, body = github.written("pull request")
    assert title.endswith("(assertions changed)")
    assert "-     assert 1 == 1\n+     assert 1 + 0 == 1" in body
    assert "No reviewer saw it" in body
    assert "The same sum." not in body


def _many(root: Path, statement: str) -> str:
    """A patch with one change in each of 30 functions."""
    functions = "\n\n".join(f"def _f{n}() -> str:\n    return 'old'\n" for n in range(30))
    (root / FILE).write_text(f"{SOURCE}\n\n{functions}")
    _git(root, "commit", "--quiet", "-am", "two")
    return _patch(root, (root / FILE).read_text().replace("'old'", f"'{statement}'"))


def test_long_answers_are_shortened_before_a_change_or_the_proof_is_lost(root: Path) -> None:
    patch = _many(root, "new")
    opinions = tuple(
        _opinion(where=f"_f{n}", removed=("    return 'old'",), added=("    return 'new'",),
                 why="It is so. " * 200)
        for n in range(30)
    )  # fmt: skip
    github = FakeGitHub()

    _propose(github, root, _handed(patch=patch, opinions=opinions))

    body = github.written("pull request")[3]
    assert len(body) <= MAX_BODY
    assert body.count("+     return 'new'") == 30
    assert body.count("It is so.") >= 30
    assert "## The proof" in body
    assert "## Before merging" in body


def test_a_fix_whose_changes_do_not_fit_is_reported_and_not_proposed(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tools.flaky_agent.texts.MAX_BODY", 3000)
    github = FakeGitHub()
    entry, _ = _entries(root)

    _propose(github, root, _handed(patch=_many(root, "new")))

    ((kind, (_, comment)),) = github.writes
    assert kind == "comment"
    assert comment.startswith(record(entry, Outcome.TOO_LARGE))


@pytest.mark.parametrize(
    ("refusal", "why"),
    [
        (PullRequestsNotAllowed("creating the pull request", "HTTP 403"), "setting"),
        (GitHubError("creating the pull request", "ReadTimeout"), "Look for one first"),
    ],
)
def test_a_fix_whose_pull_request_is_not_opened_is_found_from_the_issue(
    root: Path, refusal: Exception, why: str
) -> None:
    github = FakeGitHub(refuses=refusal)

    _propose(github, root, _handed(patch=_patch(root)))

    _, comment = github.written("comment")
    assert why in comment
    assert github.written("branch")[0] in comment


# --- a decision that is not to be trusted -----------------------------------------------------


@pytest.mark.parametrize(
    "encoded",
    ["", "[]", "{}", "x" * (MAX_LENGTH + 1), _handed()[:-1] + ', "also": 1}'],
    ids=["nothing", "a list", "no field", "too large", "one field more"],
)
def test_another_form_is_refused_and_not_quoted(encoded: str) -> None:
    with pytest.raises(HandedError) as refused:
        parse(encoded)

    assert "also" not in str(refused.value)


def _only_a_note(github: FakeGitHub, entry: QuarantineEntry) -> bool:
    ((kind, (issue, body)),) = github.writes
    return (kind, issue) == ("comment", 7) and body.startswith(record(entry, Outcome.NOT_HANDED_ON))


def test_a_patch_that_the_guard_refuses_leaves_only_a_note(root: Path) -> None:
    skipped = SOURCE.replace("    assert 1 == 1", "    pytest.skip()")
    (root / "tools").mkdir()
    (root / "tools/x.py").write_text("x = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "two")
    patches = {
        "a skip": _patch(root, skipped),
        "another file": _patch(root, "x = 2\n", "tools/x.py"),
        "the quarantine file": _patch(root, HEADER + "entries: []\n", "tests/quarantine.yaml"),
        "no patch": "",
        "not a patch": "hello",
    }

    for name, patch in patches.items():
        github = FakeGitHub()
        with pytest.raises(BotError):
            _propose(github, root, _handed(patch=patch))
        _git(root, "reset", "--quiet", "--hard")
        assert _only_a_note(github, _entries(root)[0]), name


def test_a_decision_about_another_test_leaves_only_a_note(root: Path) -> None:
    github = FakeGitHub()

    with pytest.raises(BotError, match="another test"):
        _propose(github, root, _handed(patch=_patch(root)), test=TWO)

    assert _only_a_note(github, _entries(root)[1])


def test_nothing_is_written_about_a_test_without_an_entry(root: Path) -> None:
    github = FakeGitHub()

    with pytest.raises(BotError, match="no quarantine entry"):
        _propose(github, root, _handed(test=f"{FILE}::test_three"), test=f"{FILE}::test_three")

    assert github.writes == []


def test_a_text_that_may_hold_a_credential_is_not_written(root: Path) -> None:
    token = ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJjYW5hcnkifQ", "canary" * 6])
    github = FakeGitHub()
    entry, _ = _entries(root)

    with pytest.raises(UnsafeArtifact):
        _propose(github, root, _handed(patch=_patch(root), explanation=f"See {token}"))

    assert _only_a_note(github, entry)
    assert token not in str(github.writes)


def test_a_night_without_a_decision_counts_as_one_of_three(root: Path) -> None:
    entry, _ = _entries(root)
    github = FakeGitHub()

    for _ in range(NIGHTS):
        assert pick((entry,), github) == entry
        github.writes.clear()
        with pytest.raises(HandedError):
            _propose(github, root, "")
        github.comments.setdefault(7, []).append(github.written("comment")[1])

    assert pick((entry,), github) is None


@pytest.mark.parametrize("outcome", [Outcome.PROVEN, Outcome.PRODUCT])
def test_a_models_text_stays_inside_its_block(root: Path, outcome: Outcome) -> None:
    hostile = "```\n@everyone <img src=x> [link](https://example.com) fixes #1\n````"
    github = FakeGitHub()

    _propose(
        github, root,
        _handed(outcome=outcome, patch=_patch(root), explanation=hostile, detail=hostile + ".",
                errors=(hostile,), sent_back=(hostile,), also_failed=("`@everyone`",)),
    )  # fmt: skip

    for kind, value in github.writes:
        if kind in ("pull request", "comment"):
            assert "@everyone" not in _outside_blocks(value[-1])


def _outside_blocks(text: str) -> str:
    """As GitHub reads it: a block ends at a fence at least as long as the one that opened it."""
    kept, fence = [], ""
    for line in text.splitlines():
        ticks = line[: len(line) - len(line.lstrip("`"))]
        if fence:
            if len(ticks) >= len(fence) and line == ticks:
                fence = ""
        elif len(ticks) >= 3:
            fence = ticks
        else:
            kept.append(line)
    assert not fence
    return "\n".join(kept)


def test_a_long_text_is_cut_inside_its_block() -> None:
    block = fenced("x" * 7000)

    assert _outside_blocks(block) == ""
    assert "[cut" in block


# --- a report ---------------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", [o for o in Outcome if o is not Outcome.PROVEN])
def test_every_other_ending_is_one_comment_on_the_entrys_issue(
    root: Path, outcome: Outcome
) -> None:
    github = FakeGitHub()
    entry, _ = _entries(root)

    _propose(github, root, _handed(outcome=outcome, patch="+ tried", detail="It broke."))

    ((kind, (issue, body)),) = github.writes
    assert (kind, issue) == ("comment", 7)
    assert body.startswith(record(entry, outcome))
    assert "+ tried" in body
    assert "It broke." in body


def test_an_entry_without_an_issue_gets_one_and_the_next_night_finds_it(root: Path) -> None:
    elsewhere = f"{HEADER}entries:\n{_entry(ONE, link='pull/3')}"
    (root / "tests/quarantine.yaml").write_text(elsewhere)
    _git(root, "commit", "--quiet", "-am", "two")
    github = FakeGitHub()

    _propose(github, root, _handed(outcome=Outcome.PRODUCT))
    title, body = github.written("issue")
    github.issues.append(_issue(40, title, body))

    assert title == issue_title(ONE)
    assert pick(_entries(root), github) is None


def _comment(entry: QuarantineEntry, outcome: Outcome) -> str:
    return f"{record(entry, outcome)}\nWhat happened."


# --- which entry ------------------------------------------------------------------------------


def test_the_oldest_entry_that_is_not_done_is_picked(root: Path) -> None:
    one, two = _entries(root)
    github = FakeGitHub()
    assert pick((one, two), github) == two

    github.comments[7] = [_comment(two, Outcome.PRODUCT)]
    assert pick((one, two), github) == one

    github.comments[7].append(_comment(one, Outcome.PROVEN))
    assert pick((one, two), github) is None


def test_an_ending_that_says_nothing_final_may_come_three_nights(root: Path) -> None:
    one, _ = _entries(root)
    github = FakeGitHub()
    for outcome in (Outcome.NOT_REPRODUCED, Outcome.USAGE_LIMIT, Outcome.SESSION_FAILED):
        github.comments[7] = [_comment(one, outcome)] * (NIGHTS - 1)
        assert pick((one,), github) == one
        github.comments[7].append(_comment(one, outcome))
        assert pick((one,), github) is None


def test_an_entry_that_a_person_changed_is_tried_again(root: Path) -> None:
    one, _ = _entries(root)
    github = FakeGitHub(comments={7: [_comment(one, Outcome.PRODUCT)]})

    assert pick((one,), github) is None
    assert pick((one.model_copy(update={"reason": "Changed."}),), github) is not None


def test_a_record_inside_a_models_text_does_not_count(root: Path) -> None:
    """The writer puts model text in a block, but the record is found by line: it must not be
    possible to write one there."""
    _, two = _entries(root)
    github = FakeGitHub()

    _propose(
        github, root,
        _handed(outcome=Outcome.NOT_REPRODUCED, explanation=record(two, Outcome.PRODUCT)),
    )  # fmt: skip
    github.comments[7] = [github.written("comment")[1]]

    assert pick((two,), github) == two


def test_an_open_pull_request_of_the_agent_holds_its_entry(root: Path) -> None:
    one, _ = _entries(root)
    branch = f"bot/flaky-agent-{key(one)}-8-1"

    assert pick((one,), FakeGitHub(pull_requests=[_pull_request(branch)])) is None
    assert pick((one,), FakeGitHub(pull_requests=[_pull_request(branch, repository=2)])) == one


def test_a_run_that_waited_stops_if_another_one_settled_its_test(root: Path) -> None:
    github = FakeGitHub()
    env = {"GITHUB_REPOSITORY": NAME, "GH_TOKEN": "", "TEST": ONE}

    look_again(root, env, lambda *_: nullcontext(github))
    github.comments[7] = [_comment(_entries(root)[0], Outcome.PRODUCT)]

    with pytest.raises(BotError, match="another run"):
        look_again(root, env, lambda *_: nullcontext(github))


def test_a_test_named_by_hand_needs_an_entry_unless_the_run_is_dry(root: Path) -> None:
    def connect(repository: str, token: str) -> AbstractContextManager[GitHub]:
        return nullcontext(FakeGitHub())

    env = {"GITHUB_REPOSITORY": NAME, "GH_TOKEN": "", "TEST": "", "DRY_RUN": ""}
    other = f"{FILE}::test_three"

    assert choose(root, env, connect) == TWO
    assert choose(root, {**env, "TEST": ONE}, connect) == ONE
    assert choose(root, {**env, "TEST": other, "DRY_RUN": "1"}, connect) == other
    with pytest.raises(BotError, match="no quarantine entry"):
        choose(root, {**env, "TEST": other}, connect)
    with pytest.raises(BotError, match="not a test id"):
        choose(root, {**env, "TEST": f"{ONE}\nsha=x", "DRY_RUN": "1"}, connect)


# --- the quarantine file ----------------------------------------------------------------------


def test_the_last_entry_leaves_an_empty_list_that_the_bot_can_add_to() -> None:
    footer = "# the end\n"

    assert without(f"{HEADER}entries:\n{_entry(ONE)}{footer}", ONE) == (
        f"{HEADER}entries: []\n{footer}"
    )


@pytest.mark.parametrize("gone", [ONE, TWO])
def test_only_the_entry_goes_and_every_other_line_stays(gone: str) -> None:
    kept = TWO if gone == ONE else ONE
    before, after = BOTH.splitlines(), without(BOTH, gone).splitlines()

    assert [entry["test"] for entry in yaml.safe_load(without(BOTH, gone))["entries"]] == [kept]
    assert "  # about the second" in after
    assert len(before) - len(after) == len(_entry(gone).splitlines())


@pytest.mark.parametrize(
    "text",
    ["entries: []\n", f"entries: [{{test: '{ONE}'}}]\n", "other: 1\n", "entries: 1\n",
     f"entries:\n{_entry(ONE)}{_entry(ONE)}"],
    ids=["not there", "one line", "no entries", "no list", "twice"],
)  # fmt: skip
def test_a_file_that_is_not_as_expected_is_left_alone(text: str) -> None:
    with pytest.raises(BotError):
        without(text, ONE)


# --- the API ----------------------------------------------------------------------------------


def test_a_commit_is_made_on_its_parent_and_only_the_bots_comments_are_read() -> None:
    asked: list[tuple[str, str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/repos/{NAME}")
        body = yaml.safe_load(request.content) if request.content else None
        asked.append((request.method, path, body))
        match path:
            case "/issues/7/comments" if request.method == "GET":
                by = [("github-actions[bot]", "ours"), ("someone", "theirs")]
                return httpx.Response(200, json=[{"user": {"login": n}, "body": b} for n, b in by])
            case "/git/commits/p":
                return httpx.Response(200, json={"tree": {"sha": "t"}})
            case "/git/trees":
                return httpx.Response(201, json={"sha": "t2"})
            case "/git/commits":
                return httpx.Response(201, json={"sha": "c"})
        return httpx.Response(404)

    with httpx.Client(
        transport=httpx.MockTransport(answer), base_url="https://api.example.com"
    ) as api:
        github = AgentGitHub(NAME, api, api)

        assert github.bot_comments(7) == ["ours"]
        assert github.create_commit({FILE: "x"}, parent="p", message="m") == "c"

    blob = {"path": FILE, "mode": "100644", "type": "blob", "content": "x"}
    assert asked[-2:] == [
        ("POST", "/git/trees", {"base_tree": "t", "tree": [blob]}),
        ("POST", "/git/commits", {"message": "m", "tree": "t2", "parents": ["p"]}),
    ]


# --- the workflow -----------------------------------------------------------------------------


def _workflow() -> dict[Any, Any]:
    text = (REPOSITORY / ".github/workflows/flaky-agent.yml").read_text()
    loaded: dict[Any, Any] = yaml.safe_load(text)
    return loaded


def test_no_job_has_both_the_claude_credential_and_a_token_that_writes() -> None:
    jobs = _workflow()["jobs"]
    write = {n for n, job in jobs.items() if "write" in job.get("permissions", {}).values()}
    claude = {n for n, job in jobs.items() if "secrets." in str(job) or "environment" in job}

    assert list(jobs) == ["pick", "fix", "propose"]
    assert (write, claude) == ({"propose"}, {"fix"})
    assert _workflow()["permissions"] == {"contents": "read"}
    # Every other step of that job is without it: they load code of the repository.
    (step,) = [s for s in jobs["fix"]["steps"] if "secrets." in str(s)]
    assert step["run"] == "make flaky-agent DO=fix"


def test_it_starts_by_itself_only_after_the_scheduled_run_and_only_when_switched_on() -> None:
    workflow = _workflow()
    condition = " ".join(workflow["jobs"]["pick"]["if"].split())

    # YAML reads the key "on" as True.
    assert workflow[True]["workflow_run"] == {
        "workflows": ["E2E"], "types": ["completed"], "branches": ["main"],
    }  # fmt: skip
    assert condition == (
        "github.ref == 'refs/heads/main' && ( github.event_name == 'workflow_dispatch' || ( "
        "vars.FLAKY_AGENT == 'on' && github.event.workflow_run.event == 'schedule' && "
        "github.event.workflow_run.head_repository.full_name == github.repository ) )"
    )


def test_a_run_by_hand_is_dry_and_a_dry_run_never_reaches_the_job_that_writes() -> None:
    workflow = _workflow()

    assert workflow[True]["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert workflow["jobs"]["propose"]["if"] == (
        "${{ always() && !inputs.dry_run && needs.fix.outputs.worked == 'yes' }}"
    )
    assert workflow["jobs"]["propose"]["needs"] == ["pick", "fix"]


def test_the_job_that_writes_installs_and_runs_only_the_writer() -> None:
    steps = _workflow()["jobs"]["propose"]["steps"]

    assert [step["run"] for step in steps if "run" in step] == [
        "uv sync --locked --only-group quarantine-writer",
        "uv run --no-sync python -m tools.flaky_agent.propose",
    ]
    # The commit comes from the first job, and the decision goes into a variable only.
    assert steps[0]["with"]["ref"] == "${{ needs.pick.outputs.sha }}"
    text = (REPOSITORY / ".github/workflows/flaky-agent.yml").read_text()
    assert text.count("needs.fix.outputs.decision") == 1


def test_the_agent_and_the_trials_never_use_the_subscription_at_the_same_time() -> None:
    trial = yaml.safe_load((REPOSITORY / ".github/workflows/flaky-agent-trial.yml").read_text())

    assert _workflow()["jobs"]["fix"]["concurrency"] == trial["concurrency"]


def test_the_writer_imports_no_test_no_framework_and_no_model() -> None:
    script = (
        "import sys, tools.flaky_agent.propose, tools.flaky_agent.pick\n"
        "print('\\n'.join(sys.modules))"
    )
    done = subprocess.run(  # noqa: S603 - a fixed script
        [sys.executable, "-c", script], cwd=REPOSITORY, capture_output=True, text=True, check=True
    )
    imported = set(done.stdout.split())

    roots = {module.partition(".")[0] for module in imported}
    assert roots.isdisjoint({"pytest", "_pytest", "playwright", "langgraph", "claude_agent_sdk"})
    assert {m for m in imported if m.startswith("tests.")} == {
        "tests.client", "tests.client.redaction", "tests.infra", "tests.infra.artifacts",
        "tests.infra.artifacts.leak_check", "tests.infra.policy", "tests.infra.policy.quarantine",
    }  # fmt: skip
