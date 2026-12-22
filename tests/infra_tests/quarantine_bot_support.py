"""What the quarantine bot's tests share: a throwaway checkout with real git history, and a
GitHub that lives in memory and records every write."""

from __future__ import annotations

import datetime
import io
import json
import shutil
import subprocess
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.quarantine_bot.bot import QuarantineBot
from tools.quarantine_bot.github import (
    Artifact,
    ArtifactTooLarge,
    FileContent,
    GitHubError,
    Issue,
    PullRequest,
    PullRequestsNotAllowed,
    Repository,
    WorkflowRun,
)
from tools.quarantine_bot.history import QUARANTINE_PATH
from tools.quarantine_bot.propose import propose

NAME = "example/skyhaul"
REPOSITORY_ID = 100
FORK_ID = 200
NOW = datetime.datetime(2026, 12, 7, 7, 0, tzinfo=datetime.UTC)
BRANCH = "bot/e2e-quarantine-900-1"
FILE = "tests/e2e/api/test_sample.py"
ONE, TWO = f"{FILE}::TestSample::test_one", f"{FILE}::TestSample::test_two"
CASE_A, CASE_B = f"{FILE}::TestSample::test_cases[a]", f"{FILE}::TestSample::test_cases[b]"
KNOWN = frozenset({ONE, TWO, CASE_A, CASE_B})
SOURCE = """
class TestSample:
    def test_one(self): pass
    def test_two(self): pass
    def test_cases(self, case): pass
"""
HEADER = "# Quarantined tests.\n#\n#  - test: an example in a comment\n"
EMPTY = HEADER + "entries: []\n"


def entry(test: str, state: str = "flaky", *links: str) -> str:
    shown = "".join(f"      - {link}\n" for link in links or ("https://example.com/why",))
    return (
        f"  - test: {test}\n    state: {state}  # by a person\n    date: 2026-11-01\n"
        f"    reason: Fails now and then.\n    links:\n{shown}"
    )


def entries(*blocks: str) -> str:
    return HEADER + "entries:\n" + "".join(blocks)


class Checkout:
    """main, as the workflow checks it out."""

    def __init__(self, root: Path, quarantine: str = EMPTY) -> None:
        self.root = root
        self._git_path = shutil.which("git") or "git"
        (root / FILE).parent.mkdir(parents=True)
        (root / FILE).write_text(SOURCE)
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit(quarantine)

    def git(self, *args: str) -> str:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        done = subprocess.run(  # noqa: S603 - fixed arguments
            [self._git_path, *identity, "-c", "commit.gpgsign=false", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit(self, quarantine: str | None = None) -> str:
        """A commit on main, changing the quarantine file if one is given."""
        if quarantine is not None:
            (self.root / QUARANTINE_PATH).write_text(quarantine)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "--message=change")
        return self.head

    @property
    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    @property
    def quarantine(self) -> str:
        return (self.root / QUARANTINE_PATH).read_text()


def results(
    outcomes: Mapping[str, str], run_set: str = "main", **changes: object
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": 1,
        "run_set": run_set,
        "retries_enabled": True,
        "exit_status": 1 if "failed" in outcomes.values() else 0,
        "finished_at": "2026-12-06T02:30:00Z",
        "summary": {o: 0 for o in ("passed", "failed", "skipped", "flaky")},
        "flaky": [t for t, o in outcomes.items() if o == "flaky"],
        "tests": [
            {
                "test": test,
                "outcome": outcome,
                "attempts": 2,
                "quarantine": None,
                "first_error": "ERROR-TEXT @someone",
            }
            for test, outcome in outcomes.items()
        ],
    }
    return document | changes


def zipped(members: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class FakeGitHub:
    def __init__(self, checkout: Checkout) -> None:
        self.checkout = checkout
        self.runs: list[WorkflowRun] = []
        self.run_artifacts: dict[int, list[Artifact]] = {}
        self.archives: dict[int, bytes] = {}
        self.pull_requests: list[PullRequest] = []
        self.issues: list[Issue] = []
        self.writes: list[str] = []
        self.downloaded: list[int] = []
        self.branches: dict[str, str] = {}
        self.committed: dict[str, str] = {}
        """branch -> the new content of the quarantine file"""
        self.messages: list[str] = []
        self.pr_texts: list[str] = []
        self.refuse_pull_requests = False
        self.lose_pull_request_answer: str | None = None
        """"opened" or "not opened": what happened before the answer was lost."""
        self.failing: str | None = None

    # --- setting the scene -----------------------------------------------------------------

    def run(self, run_id: int, **changes: object) -> None:
        """A run of the E2E workflow: trusted and of the tip of main, unless changed."""
        fields: dict[str, Any] = {
            "id": run_id,
            "path": ".github/workflows/e2e.yml",
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": self.checkout.head,
            "created_at": NOW - datetime.timedelta(days=1),
            "repository": {"id": REPOSITORY_ID},
            "head_repository": {"id": REPOSITORY_ID},
        }
        self.runs.append(WorkflowRun.model_validate(fields | changes))

    def upload(
        self,
        run_id: int,
        content: dict[str, Any] | bytes,
        *,
        run_set: str = "main",
        attempt: int = 1,
        name: str | None = None,
        archive: bytes | None = None,
        expired: bool = False,
    ) -> None:
        data = content if isinstance(content, bytes) else json.dumps(content).encode()
        packed = archive if archive is not None else zipped({f"{run_set}.json": data})
        artifact_id = len(self.archives) + 1
        self.archives[artifact_id] = packed
        self.run_artifacts.setdefault(run_id, []).append(
            Artifact.model_validate(
                {
                    "id": artifact_id,
                    "name": name or f"e2e-{run_set}-results-attempt-{attempt}",
                    "size_in_bytes": len(packed),
                    "expired": expired,
                    "workflow_run": {"id": run_id, "head_repository_id": REPOSITORY_ID},
                }
            )
        )

    def tested(
        self,
        outcomes: Mapping[str, str],
        *run_ids: int,
        run_set: str = "main",
        **run: object,
    ) -> None:
        """Runs of main that each uploaded these results."""
        for run_id in run_ids:
            self.run(run_id, **run)
            self.upload(run_id, results(outcomes, run_set), run_set=run_set)

    def add_issue(
        self,
        number: int,
        title: str,
        state: str = "open",
        body: str = "",
        closed_at: datetime.datetime | None = None,
    ) -> None:
        self.issues.append(
            Issue(
                id=number,
                number=number,
                html_url=f"https://github.com/{NAME}/issues/{number}",
                state=state,
                title=title,
                body=body,
                closed_at=closed_at,
            )
        )

    def open_pull_request(
        self, ref: str, repository_id: int = REPOSITORY_ID, base: str = "main"
    ) -> None:
        self.pull_requests.append(
            PullRequest.model_validate(
                {
                    "number": 5,
                    "html_url": f"https://github.com/{NAME}/pull/5",
                    "head": {"ref": ref, "repo": {"id": repository_id}},
                    "base": {"ref": base},
                }
            )
        )

    # --- the GitHub the bot sees -----------------------------------------------------------

    def _call(self, method: str) -> None:
        if self.failing == method:
            raise GitHubError(method, "HTTP 502")

    def repository(self) -> Repository:
        return Repository(id=REPOSITORY_ID, full_name=NAME, default_branch="main")

    def branch_tip(self, branch: str) -> str:
        return self.checkout.head

    def workflow_runs(
        self, workflow: str, *, branch: str, since: datetime.datetime
    ) -> list[WorkflowRun]:
        self._call("workflow_runs")
        return self.runs

    def artifacts(self, run_id: int) -> list[Artifact]:
        self._call("artifacts")
        return self.run_artifacts.get(run_id, [])

    def download_artifact(self, artifact_id: int, *, max_bytes: int) -> bytes:
        self._call("download_artifact")
        self.downloaded.append(artifact_id)
        if len(self.archives[artifact_id]) > max_bytes:
            raise ArtifactTooLarge
        return self.archives[artifact_id]

    def open_pull_requests(self) -> list[PullRequest]:
        return self.pull_requests

    def pull_requests_for(self, *, head: str, base: str) -> list[PullRequest]:
        self._call("pull_requests_for")
        owner, _, branch = head.partition(":")
        assert owner == NAME.partition("/")[0]
        return [p for p in self.pull_requests if (p.head.ref, p.base.ref) == (branch, base)]

    def issue(self, number: int) -> Issue:
        self._call("issue")
        (found,) = [i for i in self.issues if i.number == number]
        return found

    def bot_issues(self) -> list[Issue]:
        return self.issues

    def read_file(self, path: str, *, ref: str) -> FileContent:
        return FileContent(self.checkout.git("show", f"{ref}:{path}") + "\n", "blob")

    def create_issue(self, title: str, body: str) -> Issue:
        self.writes.append("create_issue")
        self.add_issue(40 + len(self.issues), title, body=body)
        return self.issues[-1]

    def create_branch(self, branch: str, *, sha: str) -> None:
        assert branch not in self.branches
        self.writes.append("create_branch")
        self.branches[branch] = sha

    def update_file(
        self, path: str, text: str, *, blob_sha: str, branch: str, message: str
    ) -> None:
        assert path == QUARANTINE_PATH
        assert branch in self.branches
        self.writes.append("update_file")
        self.committed[branch] = text
        self.messages.append(message)

    def create_pull_request(self, *, title: str, head: str, base: str, body: str) -> PullRequest:
        if self.refuse_pull_requests:
            raise PullRequestsNotAllowed("creating the pull request", "HTTP 403")
        assert base == "main"
        if self.lose_pull_request_answer == "not opened":
            raise GitHubError("creating the pull request", "ReadTimeout")
        self.writes.append("create_pull_request")
        self.pr_texts.append(f"{title}\n{body}")
        self.open_pull_request(head)
        if self.lose_pull_request_answer == "opened":
            raise GitHubError("creating the pull request", "ReadTimeout")
        return self.pull_requests[-1]


class Scene:
    def __init__(self, root: Path, quarantine: str = EMPTY) -> None:
        self.checkout = Checkout(root, quarantine)
        self.github = FakeGitHub(self.checkout)
        self.log: list[str] = []

    def run(
        self,
        *,
        dry_run: bool = False,
        known: Sequence[str] | frozenset[str] = KNOWN,
        branch: str = BRANCH,
    ) -> str:
        """One run of the workflow: the job that decides and, if it puts a decision out, the
        job that writes. Only the encoded decision passes between them. Returns the log."""
        decided = self.decide(dry_run=dry_run, known=known)
        if decided is not None:
            self.propose(decided, branch=branch)
        return "\n".join(self.log)

    def decide(
        self, *, dry_run: bool = False, known: Sequence[str] | frozenset[str] = KNOWN
    ) -> str | None:
        bot = QuarantineBot(self.github, self.checkout.root, lambda: known, self.log.append, NOW)
        return bot.run(dry_run=dry_run)

    def propose(self, decided: str, *, branch: str = BRANCH) -> None:
        propose(
            self.github,
            self.checkout.root,
            decided,
            branch=branch,
            today=NOW.date(),
            log=self.log.append,
        )

    @property
    def proposed(self) -> str:
        (text,) = self.github.committed.values()
        return text

    @property
    def everything_written(self) -> str:
        """All the text the bot puts out: log, file, commit, pull request and issues."""
        issues = [f"{i.title}\n{i.body}" for i in self.github.issues]
        texts = [*self.log, *self.github.committed.values(), *self.github.messages]
        return "\n".join([*texts, *self.github.pr_texts, *issues])
