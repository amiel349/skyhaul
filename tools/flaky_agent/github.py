"""The GitHub REST API, as far as the flaky-test agent needs more of it than the quarantine bot."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Final, Protocol

from pydantic import BaseModel

from tools.quarantine_bot.github import (
    BOT_LOGIN,
    Issue,
    PullRequest,
    Repository,
    RestGitHub,
    connect_as,
)

FILE_MODE: Final = "100644"


class GitHub(Protocol):
    def repository(self) -> Repository: ...
    def open_pull_requests(self) -> list[PullRequest]: ...
    def bot_issues(self) -> list[Issue]: ...
    def bot_comments(self, issue: int) -> list[str]: ...
    def create_issue(self, title: str, body: str) -> Issue: ...
    def comment(self, issue: int, body: str) -> None: ...
    def create_commit(self, files: Mapping[str, str], *, parent: str, message: str) -> str: ...
    def create_branch(self, branch: str, *, sha: str) -> None: ...
    def create_pull_request(
        self, *, title: str, head: str, base: str, body: str
    ) -> PullRequest: ...


class AgentGitHub(RestGitHub):
    def bot_comments(self, issue: int) -> list[str]:
        """What a workflow of this repository wrote there. Anyone can comment in a public
        repository, so other authors are left out."""
        action = "listing the comments"
        return [
            str(item.get("body") or "")
            for item in self._linked(action, f"/issues/{issue}/comments", {})
            if (item.get("user") or {}).get("login") == BOT_LOGIN
        ]

    def comment(self, issue: int, body: str) -> None:
        self._post("commenting", f"/issues/{issue}/comments", _Created, {"body": body})

    def create_commit(self, files: Mapping[str, str], *, parent: str, message: str) -> str:
        """A commit on ``parent`` with the new content of files that exist there. No branch
        points to it yet."""
        base = self._get("reading a commit", f"/git/commits/{parent}", _Commit).tree.sha
        entries = [
            {"path": path, "mode": FILE_MODE, "type": "blob", "content": content}
            for path, content in files.items()
        ]
        tree = self._post(
            "creating a tree", "/git/trees", _Named, {"base_tree": base, "tree": entries}
        )
        body = {"message": message, "tree": tree.sha, "parents": [parent]}
        return self._post("creating a commit", "/git/commits", _Named, body).sha


def connect(repository: str, token: str) -> AbstractContextManager[AgentGitHub]:
    return connect_as(AgentGitHub, "flaky-agent", repository, token)


class _Created(BaseModel):
    id: int


class _Named(BaseModel):
    sha: str


class _Commit(BaseModel):
    tree: _Named
