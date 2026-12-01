"""The service log lines a failed test gets: what is kept of the raw logs, what withholds
them, and that collecting them never changes a test's result."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.infra.artifacts.publishing import ApprovedBinaries, TestArtifacts
from tests.infra.artifacts.redaction import Redactor
from tests.infra.artifacts.service_logs import ServiceLogCollector, filtered_lines
from tests.infra_tests.conftest import Project

MINE = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Qp72mXv9"])


STACK_SECRET = _canary("Stack")


def _line(**fields: object) -> str:
    return json.dumps(fields)


class Logs:
    def __init__(self, *lines: str) -> None:
        self.lines = lines

    def secret_values(self) -> tuple[str, ...]:
        return (STACK_SECRET,)

    def lines_since(self, since: datetime) -> str:
        return "\n".join(self.lines)


def _collect(root: Path, logs: Logs) -> dict[str, str]:
    kept: dict[str, str] = {}
    artifacts = TestArtifacts(
        redactor := Redactor(),
        ApprovedBinaries(),
        None,
        root,
        lambda data, name, extension: kept.update({name: data.decode()}),
    )
    ServiceLogCollector(logs, redactor).collect(artifacts, {MINE}, datetime.now(UTC))
    return kept


def test_only_lines_with_an_id_of_the_test_are_kept_with_the_allowed_fields() -> None:
    raw = "\n".join(
        [
            _line(ts="2", msg="by request id", request_id=MINE, headers={"a": "b"}, body="x"),
            _line(ts="1", msg="by correlation id", correlation_id=MINE, counters={"n": 1}),
            _line(ts="3", msg="another test's", correlation_id=OTHER),
            _line(ts="4", msg="no id", correlation_id=None),
            f"[gunicorn] not JSON, though it names {MINE}",
            json.dumps([MINE]),
        ]
    )

    kept = [json.loads(line) for line in filtered_lines(raw, {MINE}, lambda text: text)]

    assert kept == [
        {"ts": "1", "msg": "by correlation id", "correlation_id": MINE},
        {"ts": "2", "msg": "by request id", "request_id": MINE},
    ]


def test_planted_secrets_in_msg_and_exc_are_redacted(tmp_path: Path) -> None:
    password = _canary("Url")
    line = _line(
        correlation_id=MINE,
        msg=f"connect failed with {STACK_SECRET}",
        exc=f"Traceback: postgresql://api:{password}@db/x Authorization: Bearer {'a1' * 20}",
    )

    kept = _collect(tmp_path, Logs(line))

    text = kept["service logs"]
    assert "connect failed" in text
    assert not any(value in text for value in (STACK_SECRET, password, "a1" * 20))


def test_a_planted_leak_that_redaction_misses_withholds_the_whole_log(tmp_path: Path) -> None:
    # A token inside base64: the redactor does not decode it, the leak check does.
    # Made at run time: no token-shaped literal belongs in the repository.
    parts = ('{"alg":"HS256"}', '{"sub":"canary"}', "signature")
    token = ".".join(base64.urlsafe_b64encode(p.encode()).decode().rstrip("=") for p in parts)
    hidden = base64.b64encode(f"token {token}".encode()).decode()

    kept = _collect(
        tmp_path,
        Logs(_line(correlation_id=MINE, msg="fine"), _line(correlation_id=MINE, msg=hidden)),
    )

    assert list(kept) == ["service logs withheld"]
    assert "base64" in kept["service logs withheld"]
    assert hidden not in kept["service logs withheld"]


# A throwaway project whose service logs come from a fake: the framework's own plugin
# decides when they are read and where they go.
FAKE_SOURCE = """
from tests.infra import plugins

class FakeLogs:
    def __init__(self, stack, *, timeout):
        pass

    def secret_values(self):
        return ()

    def lines_since(self, since):
        {body}

plugins.E2EStackLogs = FakeLogs
"""
TESTS = f"""
from pathlib import Path
from tests.infra import plugins

MINE = "{MINE}"

def _call(request):
    request.config.stash[plugins.ARTIFACTS].log.record("http", correlation_id=MINE)

def test_fails_then_passes(request):
    _call(request)
    marker = Path(__file__).with_name("called")
    if not marker.exists():
        marker.touch()
        raise AssertionError("first attempt")

def test_passes(request):
    _call(request)
"""
WORKS = f"""return '{{"correlation_id": "{MINE}", "msg": "served"}}'"""


@pytest.mark.parametrize(
    ("body", "artifact", "content"),
    [
        (WORKS, "service-logs.txt", "served"),
        ("raise OSError('docker is gone')", "service-logs-withheld.txt", "not collected: OSError"),
        (
            "import pytest; pytest.fail('timeout')",
            "service-logs-withheld.txt",
            "not collected: Failed",
        ),
    ],
    ids=["collected", "collection-fails", "collection-times-out"],
)
def test_a_failed_attempt_gets_its_service_logs_and_its_result_never_changes(
    project: Project, body: str, artifact: str, content: str
) -> None:
    conftest = project.root / "conftest.py"
    conftest.write_text(conftest.read_text() + FAKE_SOURCE.format(body=body))
    project.write("tests/api/test_sample.py", TESTS)

    result = project.run(
        "--skyhaul-retries",
        "--skyhaul-service-logs=e2e-stack",
        "--skyhaul-artifacts=out/artifacts",
        "--alluredir=out/allure",
    )

    assert result.parseoutcomes() == {"passed": 2, "rerun": 1}
    kept = sorted((project.root / "out/artifacts").rglob("*.txt"))
    # Of the failed first attempt alone: nothing of a passing one.
    assert [(p.parent.name, p.name) for p in kept] == [("attempt-1", artifact)]
    assert content in kept[0].read_text()
    attachments = (project.root / "out/allure").glob("*-attachment.txt")
    assert any(content in path.read_text() for path in attachments)
