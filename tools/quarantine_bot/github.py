"""The GitHub REST API, as far as the bot needs it. The only module that uses the network.

A list is returned whole or not at all: a page that is missing raises. Errors name the action
and the HTTP status only: a URL may be a signed download link, and a header holds the token.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from tools.quarantine_bot.errors import BotError

PAGE_SIZE: Final = 100
MAX_PAGES: Final = 50
MAX_FILTERED_RUNS: Final = 1000
"""A filtered list of workflow runs ends here, whatever its total says."""
BOT_LOGIN: Final = "github-actions[bot]"
"""The author of everything written with a workflow's own token."""
PR_REFUSED_BY_SETTING: Final = "not permitted to create"
TIMEOUT_SECONDS: Final = 30.0


class GitHubError(BotError):
    def __init__(self, action: str, why: str) -> None:
        super().__init__(f"GitHub API: {action} failed ({why})")


class PullRequestsNotAllowed(GitHubError):
    """The repository does not let a workflow open pull requests."""


class ArtifactTooLarge(Exception):
    pass


class Repository(BaseModel):
    id: int
    full_name: str
    default_branch: str


class RepositoryId(BaseModel):
    id: int


class WorkflowRun(BaseModel):
    id: int
    path: str
    event: str
    status: str
    conclusion: str | None
    head_branch: str | None
    head_sha: str
    created_at: datetime.datetime
    repository: RepositoryId
    head_repository: RepositoryId | None
    """None when the repository the run's commit came from is gone."""


class ArtifactRun(BaseModel):
    id: int
    head_repository_id: int | None


class Artifact(BaseModel):
    id: int
    name: str
    size_in_bytes: int
    expired: bool
    workflow_run: ArtifactRun


class Issue(BaseModel):
    id: int
    number: int
    html_url: str
    state: str
    title: str
    body: str | None
    closed_at: datetime.datetime | None = None


class Head(BaseModel):
    ref: str
    repo: RepositoryId | None


class Base(BaseModel):
    ref: str


class PullRequest(BaseModel):
    number: int
    html_url: str
    head: Head
    base: Base


@dataclass(frozen=True)
class FileContent:
    text: str
    blob_sha: str


class GitHub(Protocol):
    def repository(self) -> Repository: ...
    def branch_tip(self, branch: str) -> str: ...
    def workflow_runs(
        self, workflow: str, *, branch: str, since: datetime.datetime
    ) -> list[WorkflowRun]: ...
    def artifacts(self, run_id: int) -> list[Artifact]: ...
    def download_artifact(self, artifact_id: int, *, max_bytes: int) -> bytes: ...
    def open_pull_requests(self) -> list[PullRequest]: ...
    def pull_requests_for(self, *, head: str, base: str) -> list[PullRequest]: ...
    def issue(self, number: int) -> Issue: ...
    def bot_issues(self) -> list[Issue]: ...
    def read_file(self, path: str, *, ref: str) -> FileContent: ...
    def create_issue(self, title: str, body: str) -> Issue: ...
    def create_branch(self, branch: str, *, sha: str) -> None: ...
    def update_file(
        self, path: str, text: str, *, blob_sha: str, branch: str, message: str
    ) -> None: ...
    def create_pull_request(
        self, *, title: str, head: str, base: str, body: str
    ) -> PullRequest: ...


class RestGitHub:
    """``api`` sends the token. ``downloads`` fetches an artifact from the storage GitHub
    redirects to, and must hold no credential."""

    def __init__(self, repository: str, api: httpx.Client, downloads: httpx.Client) -> None:
        self._base = f"/repos/{repository}"
        self._api = api
        self._downloads = downloads

    def repository(self) -> Repository:
        return self._get("reading the repository", "", Repository)

    def branch_tip(self, branch: str) -> str:
        return self._get("reading a branch", f"/git/ref/heads/{branch}", _Ref).object.sha

    def workflow_runs(
        self, workflow: str, *, branch: str, since: datetime.datetime
    ) -> list[WorkflowRun]:
        params = {"branch": branch, "created": f">={since:%Y-%m-%dT%H:%M:%SZ}"}
        return self._counted(
            "listing the workflow runs",
            f"/actions/workflows/{workflow}/runs",
            "workflow_runs",
            WorkflowRun,
            params,
            limit=MAX_FILTERED_RUNS,
        )

    def artifacts(self, run_id: int) -> list[Artifact]:
        return self._counted(
            "listing a run's artifacts",
            f"/actions/runs/{run_id}/artifacts",
            "artifacts",
            Artifact,
            {},
        )

    def download_artifact(self, artifact_id: int, *, max_bytes: int) -> bytes:
        action = "downloading an artifact"
        response = self._send(action, "GET", f"/actions/artifacts/{artifact_id}/zip", expect=302)
        location = response.headers.get("location", "")
        if not location.startswith("https://"):
            raise GitHubError(action, "no https download address")
        received = bytearray()
        try:
            with self._downloads.stream("GET", location) as download:
                if download.status_code != 200:
                    raise GitHubError(action, f"HTTP {download.status_code}")
                for chunk in download.iter_bytes():
                    received += chunk
                    if len(received) > max_bytes:
                        raise ArtifactTooLarge
        except httpx.HTTPError as exc:
            raise GitHubError(action, type(exc).__name__) from None
        return bytes(received)

    def open_pull_requests(self) -> list[PullRequest]:
        action = "listing the open pull requests"
        return [
            _parse(action, PullRequest, item)
            for item in self._linked(action, "/pulls", {"state": "open"})
        ]

    def pull_requests_for(self, *, head: str, base: str) -> list[PullRequest]:
        """Open and closed. ``head`` is ``owner:branch``."""
        action = "looking up the pull request"
        params = {"state": "all", "head": head, "base": base}
        return [
            _parse(action, PullRequest, item) for item in self._linked(action, "/pulls", params)
        ]

    def issue(self, number: int) -> Issue:
        return self._get("reading an issue", f"/issues/{number}", Issue)

    def bot_issues(self) -> list[Issue]:
        """Open and closed issues that a workflow of this repository created. Anyone can open
        an issue in a public repository, so other authors are left out."""
        action = "listing the issues"
        params = {"state": "all", "creator": BOT_LOGIN}
        return [
            _parse(action, Issue, item)
            for item in self._linked(action, "/issues", params)
            # The issues API lists pull requests too.
            if "pull_request" not in item and (item.get("user") or {}).get("login") == BOT_LOGIN
        ]

    def read_file(self, path: str, *, ref: str) -> FileContent:
        found = self._get("reading a file", f"/contents/{path}", _Content, {"ref": ref})
        if found.encoding != "base64":
            raise GitHubError("reading a file", "unexpected encoding")
        return FileContent(base64.b64decode(found.content).decode(), found.sha)

    def create_issue(self, title: str, body: str) -> Issue:
        return self._post("creating an issue", "/issues", Issue, {"title": title, "body": body})

    def create_branch(self, branch: str, *, sha: str) -> None:
        """Creates only: the API refuses a branch that exists."""
        body = {"ref": f"refs/heads/{branch}", "sha": sha}
        self._send("creating a branch", "POST", "/git/refs", expect=201, json=body)

    def update_file(
        self, path: str, text: str, *, blob_sha: str, branch: str, message: str
    ) -> None:
        """One commit on ``branch``. Refused if the file is no longer the one ``blob_sha``
        names."""
        body = {
            "message": message,
            "content": base64.b64encode(text.encode()).decode(),
            "sha": blob_sha,
            "branch": branch,
        }
        self._send("committing the file", "PUT", f"/contents/{path}", expect=200, json=body)

    def create_pull_request(self, *, title: str, head: str, base: str, body: str) -> PullRequest:
        payload = {"title": title, "head": head, "base": base, "body": body}
        return self._post("creating the pull request", "/pulls", PullRequest, payload)

    # --- the requests ----------------------------------------------------------------------

    def _send(
        self,
        action: str,
        method: str,
        url: str,
        *,
        expect: int,
        params: Mapping[str, str | int] | None = None,
        json: Mapping[str, Any] | None = None,
    ) -> httpx.Response:
        full = url if url.startswith("https://") else f"{self._base}{url}"
        try:
            response = self._api.request(method, full, params=params, json=json)
        except httpx.HTTPError as exc:
            raise GitHubError(action, type(exc).__name__) from None
        if response.status_code != expect:
            refused = response.status_code in (403, 422) and PR_REFUSED_BY_SETTING in response.text
            error = PullRequestsNotAllowed if refused else GitHubError
            raise error(action, f"HTTP {response.status_code}")
        return response

    def _get[T: BaseModel](
        self,
        action: str,
        url: str,
        model: type[T],
        params: Mapping[str, str | int] | None = None,
    ) -> T:
        response = self._send(action, "GET", url, expect=200, params=params)
        return _parse(action, model, _json(action, response))

    def _post[T: BaseModel](
        self, action: str, url: str, model: type[T], body: Mapping[str, Any]
    ) -> T:
        response = self._send(action, "POST", url, expect=201, json=body)
        return _parse(action, model, _json(action, response))

    def _counted[T: (WorkflowRun, Artifact)](
        self,
        action: str,
        url: str,
        key: str,
        model: type[T],
        params: Mapping[str, str],
        *,
        limit: int | None = None,
    ) -> list[T]:
        """A list whose pages say how long it is. It is returned only if every page says the
        same length and the pages hold exactly that many different items. Anything else means
        the list changed while it was read, or a page is missing."""
        found: dict[int, T] = {}
        expected: int | None = None
        for page in range(1, MAX_PAGES + 1):
            query: dict[str, str | int] = {**params, "per_page": PAGE_SIZE, "page": page}
            document = _json(action, self._send(action, "GET", url, expect=200, params=query))
            try:
                total, items = int(document["total_count"]), list(document[key])
            except (KeyError, TypeError, ValueError):
                raise GitHubError(action, "unexpected response") from None
            if expected is not None and total != expected:
                raise GitHubError(action, "inconsistent pages: the total changed")
            expected = total
            if limit is not None and total > limit:
                raise GitHubError(action, f"incomplete: more than {limit} results")
            for item in items:
                parsed = _parse(action, model, item)
                if parsed.id in found:
                    raise GitHubError(action, "inconsistent pages: an item repeats")
                found[parsed.id] = parsed
            if len(found) > total:
                raise GitHubError(action, "inconsistent pages: more items than the total")
            if len(found) == total:
                return list(found.values())
            if not items:
                break
        raise GitHubError(action, "incomplete: pages are missing")

    def _linked(self, action: str, url: str, params: Mapping[str, str]) -> Iterator[dict[str, Any]]:
        """A list that links to its next page."""
        query: Mapping[str, str | int] | None = {**params, "per_page": PAGE_SIZE}
        for _ in range(MAX_PAGES):
            response = self._send(action, "GET", url, expect=200, params=query)
            items = _json(action, response)
            if not isinstance(items, list):
                raise GitHubError(action, "unexpected response")
            yield from items
            following = response.links.get("next", {}).get("url")
            if following is None:
                return
            # The token goes wherever this points.
            if not following.startswith(f"{str(self._api.base_url).rstrip('/')}/"):
                raise GitHubError(action, "the next page is on another host")
            url, query = following, None
        raise GitHubError(action, "incomplete: too many pages")


@contextlib.contextmanager
def connect(repository: str, token: str) -> Iterator[RestGitHub]:
    """The API of ``repository``, with ``token``."""
    with connect_as(RestGitHub, "quarantine-bot", repository, token) as github:
        yield github


@contextlib.contextmanager
def connect_as[G: RestGitHub](
    client: type[G], agent: str, repository: str, token: str
) -> Iterator[G]:
    """With a client that can do more. GITHUB_API_URL is set by the runner."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": agent,
    }
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    with (
        httpx.Client(base_url=api_url, headers=headers, timeout=TIMEOUT_SECONDS) as api,
        # No headers of the API's: the download address is another host.
        httpx.Client(timeout=TIMEOUT_SECONDS) as downloads,
    ):
        yield client(repository, api, downloads)


class _Object(BaseModel):
    sha: str


class _Ref(BaseModel):
    object: _Object


class _Content(BaseModel):
    content: str
    encoding: str
    sha: str


def _json(action: str, response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        raise GitHubError(action, "the response is not JSON") from None


def _parse[T: BaseModel](action: str, model: type[T], data: object) -> T:
    try:
        return model.model_validate(data)
    except ValidationError:
        raise GitHubError(action, "unexpected response") from None
