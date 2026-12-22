import pytest

from tools.stress_request import find_request


def _comment(body: str, association: str = "OWNER") -> dict[str, str]:
    return {"body": body, "author_association": association}


def test_the_last_request_wins_with_its_number_of_runs() -> None:
    comments = [
        _comment("Stress: tests/e2e/api/test_a.py"),
        _comment("Please:\r\nStress:20 web/a.test.ts::a store \r\nthanks"),
        _comment("looks good"),
    ]

    assert find_request(comments) == ("web/a.test.ts::a store", "20")


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR"])
def test_a_request_of_someone_without_write_access_is_ignored(association: str) -> None:
    comments = [_comment("Stress: a.py"), _comment("Stress:500 b.py", association)]

    assert find_request(comments) == ("a.py", "")


@pytest.mark.parametrize("body", ["write `Stress: a.py` in a comment", "```\nStress: a.py\n```"])
def test_text_that_only_mentions_a_request_is_not_one(body: str) -> None:
    assert find_request([_comment(body)]) is None
