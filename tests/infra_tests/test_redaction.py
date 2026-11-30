"""No secret reaches any artifact. Canaries are assembled at runtime, so that the source
lines a traceback quotes can never be what satisfies or breaks an assertion."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import PLACEHOLDER, Redactor, Secret
from tests.infra_tests.conftest import Project


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Zq81vK"])


@pytest.mark.parametrize(
    "template",
    [
        "Authorization: Bearer {}",
        "{{'authorization': 'Bearer {}'}}",
        "sent with bearer {} attached",
        "Cookie: theme=dark; skyhaul_refresh={}",
        "set-cookie: session={}; Path=/",
        "skyhaul_csrf={}; Secure",
        "X-CSRF-Token: {}",
        "postgresql://skyhaul_api:{}@127.0.0.1:25432/skyhaul",
        "redis://:{}@127.0.0.1:26379/0",
        '{{"password": "{}"}}',
        "{{'access_token': '{}'}}",
        "E2E_SIM_CONTROL_TOKEN='{}'",
        "host=db password={} dbname=skyhaul",
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIx.{}",
    ],
)
def test_a_credential_is_removed_even_if_nobody_registered_it(template: str) -> None:
    canary = _canary("Pattern")

    cleaned = Redactor().redact(template.format(canary))

    assert canary not in cleaned
    assert PLACEHOLDER in cleaned


def test_ordinary_text_is_left_alone() -> None:
    line = '{"method": "POST", "url": "http://127.0.0.1:28000/api/v1/auth/login", "status": 200}'
    prose = "a valid bearer token is required; the password needs 12 characters"

    assert Redactor().redact(line) == line
    assert Redactor().redact(prose) == prose


@pytest.mark.parametrize("spelling", [str, json.dumps, repr])
def test_a_registered_secret_is_removed_however_it_is_spelled(spelling: type) -> None:
    redactor = Redactor()
    secret = redactor.secret(_canary("Quoted") + '"\n\\end')

    cleaned = redactor.redact(f"saw {spelling(secret.reveal())}")

    assert _canary("Quoted") not in cleaned


def test_a_secret_never_shows_itself() -> None:
    secret = Secret(_canary("Wrapped"))

    assert f"{secret} {secret!r} { {'password': secret} }".count("Secret(****)") == 3


def test_the_framework_log_redacts_secrets_registered_after_the_line() -> None:
    redactor = Redactor()
    log = FrameworkLog(redactor)

    log.record("note", detail=_canary("Late"))
    redactor.register(_canary("Late"))

    assert _canary("Late") not in log.text()


_LEAKY_TEST = """
import logging
import allure
import pytest
from tests.infra.plugins import ARTIFACTS

def canary(kind):
    return "".join(["Canary", kind, "Zq81vK"])

@pytest.fixture
def run_artifacts(pytestconfig):
    return pytestconfig.stash[ARTIFACTS]

@pytest.fixture
def broken_teardown(run_artifacts):
    token = run_artifacts.redactor.secret(canary("Teardown"))
    yield
    raise RuntimeError("cleanup saw " + token.reveal())

def explode(password):
    url = "postgresql://api:" + canary("Url") + "@db/x"
    raise RuntimeError("boom " + password.reveal() + " " + url)

def test_leaks(run_artifacts, broken_teardown):
    secret = run_artifacts.redactor.secret(canary("Registered"))
    header = "Authorization: Bearer " + canary("Header")
    run_artifacts.log.record("note", detail=secret.reveal(), header=header)
    print("stdout", secret.reveal())
    logging.getLogger("product").warning("password=" + canary("Logged"))
    with allure.step("step with " + secret.reveal()):
        allure.attach("attached " + secret.reveal(), name="text")
    try:
        raise ValueError("cause " + canary("Registered"))
    except ValueError:
        explode(secret)
"""

_CANARIES = ("Registered", "Header", "Logged", "Url", "Teardown")


@pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one-process", "xdist"])
def test_a_failing_test_leaks_no_secret_into_any_output(
    project: Project, workers: list[str]
) -> None:
    project.write("tests/api/test_leaks.py", _LEAKY_TEST)

    result = project.run(
        *workers,
        "--tb=long",
        "--alluredir=allure-results",
        "--junitxml=junit.xml",
        "--skyhaul-results=results.json",
    )

    result.assert_outcomes(failed=1, errors=1)
    outputs = _every_output(project.root, result)
    leaked = [(kind, name) for kind in _CANARIES for name, text in outputs if _canary(kind) in text]
    assert leaked == []
    assert any(PLACEHOLDER in text for _, text in outputs)


def test_the_framework_log_is_attached_to_a_failed_test(project: Project) -> None:
    project.write("tests/api/test_leaks.py", _LEAKY_TEST)

    result = project.run("--alluredir=allure-results")

    result.stdout.fnmatch_lines(["*framework log (call)*", '*"event": "note"*'])
    report_dir = project.root / "allure-results"
    (report,) = [json.loads(p.read_text()) for p in report_dir.glob("*-result.json")]
    attached = [a for a in report["attachments"] if a["name"] == "framework log"]
    assert attached
    assert '"event": "note"' in (report_dir / attached[0]["source"]).read_text()


def test_an_attachment_with_no_scrubber_is_withheld(project: Project) -> None:
    project.write(
        "tests/api/test_binary.py",
        "import allure\n"
        "def test_attaches():\n"
        "    body = b'\\xff\\xfe' + ''.join(['Canary', 'Binary']).encode()\n"
        "    allure.attach(body, name='trace')\n",
    )

    project.run("--alluredir=allure-results").assert_outcomes(passed=1)

    files = [p.read_bytes() for p in (project.root / "allure-results").iterdir()]
    assert not any(b"CanaryBinary" in content for content in files)
    assert any(b"Attachment withheld" in content for content in files)


def _every_output(root: Path, result: pytest.RunResult) -> list[tuple[str, str]]:
    allure_files = sorted((root / "allure-results").iterdir())
    assert allure_files
    files = [*allure_files, root / "junit.xml", root / "results.json"]
    return [
        ("terminal", result.stdout.str() + result.stderr.str()),
        *((path.name, path.read_text()) for path in files),
    ]
