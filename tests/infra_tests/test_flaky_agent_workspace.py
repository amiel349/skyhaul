"""The checkout the flaky-test agent edits: apart from everyone's work, and reset for real."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools.flaky_agent.workspace import WorkspaceError, workspace

FILE = "tests/e2e/ui/test_a.py"
SOURCE = "def test_a() -> None:\n    assert 1 == 1\n"


def _git(root: Path, *arguments: str) -> str:
    identity = ("-c", "user.name=t", "-c", "user.email=t@localhost")
    return subprocess.run(  # noqa: S603
        ["git", *identity, *arguments],  # noqa: S607
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    (root / FILE).parent.mkdir(parents=True)
    (root / FILE).write_text(SOURCE)
    (root / "answers").mkdir()
    (root / "answers/case.md").write_text("the answer")
    _git(tmp_path, "init", "--quiet", str(root))
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "one")
    (root / ".env.e2e").write_text("not tracked")
    return root


def test_it_holds_the_commit_and_no_untracked_file(repository: Path) -> None:
    (repository / FILE).write_text("someone's unfinished work")

    with workspace(repository) as work:
        assert (work.root / FILE).read_text() == SOURCE
        assert not (work.root / ".env.e2e").exists()
        root = work.root

    assert not root.exists()
    assert str(root) not in _git(repository, "worktree", "list")
    assert (repository / FILE).read_text() == "someone's unfinished work"


def test_a_reset_removes_edits_and_new_files(repository: Path) -> None:
    with workspace(repository) as work:
        (work.root / FILE).write_text("changed")
        (work.root / "new.py").write_text("new")
        assert "-    assert 1 == 1" in work.patch()

        work.reset()

        assert work.patch() == ""
        assert not (work.root / "new.py").exists()


def test_an_edit_that_is_not_text_has_a_patch_and_is_refused(repository: Path) -> None:
    with workspace(repository) as work:
        (work.root / FILE).write_bytes(b"def test_a() -> None:\n    assert '\xff'\n")

        assert "\\xff" in work.patch()
        assert work.problems()


def test_a_case_and_what_is_hidden_are_not_part_of_the_agents_diff(
    repository: Path, tmp_path: Path
) -> None:
    (repository / FILE).write_text(SOURCE.replace("1 == 1", "2 == 2"))
    case = tmp_path / "case.patch"
    case.write_text(_git(repository, "diff"))
    _git(repository, "checkout", "--", FILE)
    before = _git(repository, "rev-parse", "HEAD")

    with workspace(repository, case=case, hidden=["answers"]) as work:
        assert "2 == 2" in (work.root / FILE).read_text()
        assert not (work.root / "answers").exists()
        assert (work.patch(), work.changes()) == ("", [])
        work.reset()
        assert "2 == 2" in (work.root / FILE).read_text()

    assert _git(repository, "rev-parse", "HEAD") == before


def test_a_case_that_no_longer_applies_is_an_error_and_leaves_nothing(
    repository: Path, tmp_path: Path
) -> None:
    case = tmp_path / "case.patch"
    case.write_text("--- a/gone.py\n+++ b/gone.py\n@@ -1 +1 @@\n-a\n+b\n")

    with pytest.raises(WorkspaceError), workspace(repository, case=case):
        pass

    assert _git(repository, "worktree", "list").count("\n") == 1
