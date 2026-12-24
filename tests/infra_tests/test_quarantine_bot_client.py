"""The bot's REST client against a mocked transport (no network), and its collection of the
repository's real E2E test ids."""

from __future__ import annotations

import datetime
import subprocess
import sys
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

import httpx
import pytest

from tests.infra_tests.conftest import REPOSITORY
from tools.quarantine_bot.decision import PLAIN_TEST_ID
from tools.quarantine_bot.github import (
    ArtifactTooLarge,
    GitHubError,
    PullRequestsNotAllowed,
    RestGitHub,
)

API = "https://api.github.test"
SINCE = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
Handler = Callable[[httpx.Request], httpx.Response]


def _client(api: Handler, downloads: Handler | None = None) -> RestGitHub:
    return RestGitHub(
        "o/r",
        httpx.Client(
            base_url=API,
            headers={"Authorization": "Bearer made-up"},
            transport=httpx.MockTransport(api),
        ),
        httpx.Client(transport=httpx.MockTransport(downloads or api)),
    )


def _artifact(number: int) -> dict[str, Any]:
    return {
        "id": number,
        "name": f"a{number}",
        "size_in_bytes": 1,
        "expired": False,
        "workflow_run": {"id": 1, "head_repository_id": 1},
    }


def _paged(total: int, *pages: list[int]) -> Handler:
    def answer(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        found = pages[page - 1] if page <= len(pages) else []
        body = {"total_count": total, "artifacts": [_artifact(n) for n in found]}
        return httpx.Response(HTTPStatus.OK, json=body)

    return answer


def test_a_counted_list_is_read_to_its_last_page() -> None:
    client = _client(_paged(3, [1, 2], [3]))

    assert [a.id for a in client.artifacts(1)] == [1, 2, 3]


def _totals(*totals: int) -> Handler:
    """Two items a page; each page says its own total."""

    def answer(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        found = [_artifact(2 * page - 1), _artifact(2 * page)]
        return httpx.Response(
            HTTPStatus.OK, json={"total_count": totals[page - 1], "artifacts": found}
        )

    return answer


@pytest.mark.parametrize(
    "answer",
    [_totals(5, 4), _totals(5, 6, 6), _paged(3, [1, 2], [2, 3]), _paged(1, [1, 2])],
    ids=["total-shrinks", "total-grows", "an-item-repeats", "more-than-the-total"],
)
def test_pages_of_a_list_that_changed_while_it_was_read_raise(answer: Handler) -> None:
    with pytest.raises(GitHubError, match="inconsistent pages"):
        _client(answer).artifacts(1)


@pytest.mark.parametrize(
    "answer",
    [
        _paged(3, [1, 2]),
        lambda request: httpx.Response(HTTPStatus.BAD_GATEWAY),
        lambda request: httpx.Response(HTTPStatus.OK, text="<html>"),
        lambda request: httpx.Response(HTTPStatus.OK, json={"artifacts": []}),
        lambda request: httpx.Response(
            HTTPStatus.OK, json={"total_count": 1, "artifacts": [{"id": 1}]}
        ),
    ],
    ids=["a-page-is-missing", "error", "not-json", "no-total", "unknown-shape"],
)
def test_a_list_that_is_incomplete_or_unreadable_raises(answer: Handler) -> None:
    with pytest.raises(GitHubError):
        _client(answer).artifacts(1)


def test_more_runs_than_a_filtered_list_can_return_raises() -> None:
    client = _client(
        lambda request: httpx.Response(
            HTTPStatus.OK, json={"total_count": 1001, "workflow_runs": []}
        )
    )

    with pytest.raises(GitHubError, match="incomplete"):
        client.workflow_runs("e2e.yml", branch="main", since=SINCE)


def test_the_token_never_goes_to_the_storage_and_its_address_is_never_in_an_error() -> None:
    signed = "https://storage.example/zip?sig=SIGNED-ADDRESS"
    seen: list[httpx.Request] = []

    def storage(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(HTTPStatus.OK, content=b"zip")
        raise httpx.ConnectError(f"cannot reach {request.url}")

    client = _client(
        lambda r: httpx.Response(HTTPStatus.FOUND, headers={"location": signed}), storage
    )

    assert client.download_artifact(1, max_bytes=3) == b"zip"
    assert "authorization" not in seen[0].headers
    with pytest.raises(GitHubError) as failed:
        client.download_artifact(1, max_bytes=3)
    assert "SIGNED-ADDRESS" not in str(failed.value)
    assert failed.value.__cause__ is None


def test_a_download_stops_at_its_limit() -> None:
    client = _client(
        lambda r: httpx.Response(
            HTTPStatus.FOUND, headers={"location": "https://storage.example/z"}
        ),
        lambda r: httpx.Response(HTTPStatus.OK, content=b"x" * 11),
    )

    with pytest.raises(ArtifactTooLarge):
        client.download_artifact(1, max_bytes=10)


def test_only_issues_a_workflow_created_are_found_on_every_page() -> None:
    def issue(number: int, login: str, **extra: object) -> dict[str, Any]:
        return {
            "id": number,
            "number": number,
            "html_url": f"https://github.com/o/r/issues/{number}",
            "state": "closed",
            "title": "t",
            "body": None,
            "user": {"login": login},
        } | extra

    def answer(request: httpx.Request) -> httpx.Response:
        if "page" in request.url.params:
            return httpx.Response(HTTPStatus.OK, json=[issue(4, "github-actions[bot]")])
        assert request.url.params["state"] == "all"
        assert request.url.params["creator"] == "github-actions[bot]"
        first = [
            issue(1, "github-actions[bot]"),
            issue(2, "outsider"),
            issue(3, "github-actions[bot]", pull_request={}),
        ]
        link = f'<{API}/repos/o/r/issues?page=2>; rel="next"'
        return httpx.Response(HTTPStatus.OK, json=first, headers={"link": link})

    assert [i.number for i in _client(answer).bot_issues()] == [1, 4]


def test_a_next_page_on_another_host_is_not_followed() -> None:
    elsewhere = '<https://elsewhere.example/pulls?page=2>; rel="next"'
    client = _client(lambda r: httpx.Response(HTTPStatus.OK, json=[], headers={"link": elsewhere}))

    with pytest.raises(GitHubError, match="another host"):
        client.open_pull_requests()


def test_a_pull_request_is_looked_up_open_or_closed_by_its_head_and_base() -> None:
    asked: list[dict[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.url.params))
        return httpx.Response(HTTPStatus.OK, json=[])

    assert _client(answer).pull_requests_for(head="o:bot/x", base="main") == []
    assert asked == [{"state": "all", "head": "o:bot/x", "base": "main", "per_page": "100"}]


def test_the_refusal_of_pull_requests_is_told_apart_and_the_answer_is_not_repeated() -> None:
    message = "GitHub Actions is not permitted to create or approve pull requests."
    client = _client(lambda r: httpx.Response(HTTPStatus.FORBIDDEN, json={"message": message}))

    with pytest.raises(PullRequestsNotAllowed, match=r"HTTP 403\)$"):
        client.create_pull_request(title="t", head="h", base="main", body="b")


def test_the_writer_imports_no_pytest_and_no_test_code_but_the_quarantine_reader() -> None:
    """The job that can write imports its entry point in an interpreter of its own."""
    script = "import sys, tools.quarantine_bot.propose\nprint('\\n'.join(sys.modules))"
    done = subprocess.run(  # noqa: S603 - a fixed script
        [sys.executable, "-c", script],
        cwd=REPOSITORY,
        capture_output=True,
        text=True,
        check=True,
    )
    imported = set(done.stdout.split())
    roots = {module.partition(".")[0] for module in imported}

    assert "tools.quarantine_bot.delivery" in imported
    assert roots.isdisjoint({"pytest", "_pytest", "pluggy", "conftest", "playwright"})
    assert {m for m in imported if m.partition(".")[0] == "tests"} == {
        "tests",
        "tests.infra",
        "tests.infra.policy",
        "tests.infra.policy.quarantine",
    }
    # Nor the code that reads the evidence, which imports the results model and so pytest.
    assert imported.isdisjoint(
        {f"tools.quarantine_bot.{m}" for m in ("bot", "evidence", "rules", "__main__")}
    )


def test_every_real_e2e_test_id_is_one_the_bot_accepts() -> None:
    """In a process of its own: collecting runs pytest."""
    script = (
        "from tools.quarantine_bot.__main__ import collected_tests\n"
        "print('\\n'.join(sorted(collected_tests())))"
    )
    done = subprocess.run(  # noqa: S603 - a fixed script
        [sys.executable, "-c", script],
        cwd=REPOSITORY,
        capture_output=True,
        text=True,
        check=True,
    )
    ids = done.stdout.split()

    assert any(i.startswith("tests/e2e/api/") for i in ids)
    assert any(i.startswith("tests/e2e/ui/") for i in ids)
    assert [i for i in ids if not PLAIN_TEST_ID.fullmatch(i)] == []
