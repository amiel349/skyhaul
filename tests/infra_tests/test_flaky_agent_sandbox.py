"""The test container of the flaky-test agent, as far as it can be checked without Docker.
What it keeps out is proved with real containers in tests/sandbox."""

from __future__ import annotations

import io
import re
import socket
import subprocess
import sys
import tarfile
import threading
import tomllib
from pathlib import Path

import pytest
import yaml

from tests.infra_tests.conftest import REPOSITORY
from tools.flaky_agent import sandbox
from tools.flaky_agent.sandbox import copy_checkout, create_arguments, read_results

CASES = sorted((REPOSITORY / "tools/flaky_agent/cases").glob("*.patch"))


def test_the_browsers_in_the_image_fit_the_locked_playwright() -> None:
    lock = tomllib.loads((REPOSITORY / "uv.lock").read_text())
    (locked,) = [p["version"] for p in lock["package"] if p["name"] == "playwright"]

    image = re.search(
        r"playwright/python:v([\d.]+)-", (REPOSITORY / sandbox.DOCKERFILE).read_text()
    )

    assert image is not None
    assert image[1] == locked, f"change the base image of {sandbox.DOCKERFILE} too"


def test_a_setting_is_named_on_the_command_line_and_its_value_never_is(tmp_path: Path) -> None:
    settings = {"E2E_ADMIN_PASSWORD": "Zq81-canary"}

    argv = create_arguments("name", tmp_path, settings, ["pytest"])

    assert argv[argv.index("--env") + 1] == "E2E_ADMIN_PASSWORD"
    assert "Zq81-canary" not in " ".join(argv)


def test_the_container_gets_nothing_it_could_use_to_get_out(tmp_path: Path) -> None:
    argv = create_arguments("name", tmp_path, {"E2E_API_URL": "x"}, ["pytest"])
    text = " ".join(argv)

    assert argv[argv.index("--user") + 1] == "10001:10001"
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    assert "--read-only" in argv
    assert "no-new-privileges:true" in argv
    assert [a for a in argv if a.startswith("type=bind")] == [
        f"type=bind,source={tmp_path},target=/repo,readonly"
    ]
    assert not re.search(r"docker\.sock|--privileged|--pid=|--pid |--ipc|=host| host", text)


def test_a_check_without_the_stack_has_no_network_and_no_settings(tmp_path: Path) -> None:
    argv = create_arguments("name", tmp_path, {}, ["mypy"])

    assert argv[argv.index("--network") + 1] == "none"
    assert "--env" not in argv
    assert argv[-2:] == ["--", "mypy"]


def test_the_copy_holds_the_tracked_files_as_they_are_now_and_nothing_else(tmp_path: Path) -> None:
    source, target = tmp_path / "source", tmp_path / "target"
    (source / "tests").mkdir(parents=True)
    target.mkdir()
    (source / "tests/test_a.py").write_text("old")
    (source / "gone.py").write_text("")
    (source / "link").symlink_to("/etc/passwd")
    for arguments in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *arguments], cwd=source, check=True)  # noqa: S603, S607
    (source / "tests/test_a.py").write_text("edited")
    (source / "gone.py").unlink()
    (source / ".env.e2e").write_text("SECRET=1")

    copy_checkout(source, target)

    files = {p.relative_to(target).as_posix() for p in target.rglob("*") if not p.is_dir()}
    assert files == {"tests/test_a.py"}
    assert (target / "tests/test_a.py").read_text() == "edited"


# --- the results file ------------------------------------------------------------------------


def _archive(member: tarfile.TarInfo, content: bytes = b"") -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        tar.addfile(member, io.BytesIO(content))
    return stream.getvalue()


def _member(size: int = 0, kind: bytes = tarfile.REGTYPE, link: str = "") -> tarfile.TarInfo:
    member = tarfile.TarInfo("results.json")
    member.size, member.type, member.linkname = size, kind, link
    return member


def test_a_plain_results_file_is_read() -> None:
    assert read_results(_archive(_member(2), b"{}")) == b"{}"


@pytest.mark.parametrize(
    "archive",
    [
        b"",
        b"not an archive",
        _archive(_member(kind=tarfile.SYMTYPE, link="/proc/self/environ")),
        _archive(_member(kind=tarfile.LNKTYPE, link="/etc/passwd")),
        _archive(_member(kind=tarfile.DIRTYPE)),
        _archive(_member(kind=tarfile.FIFOTYPE)),
        _archive(_member(sandbox.MAX_RESULTS_BYTES + 1), b"x" * (sandbox.MAX_RESULTS_BYTES + 1)),
        _archive(_member(5000), b"x" * 5000)[:2000],
    ],
    ids=["nothing", "no archive", "symlink", "hard link", "folder", "pipe", "too large", "cut"],
)
def test_anything_but_a_plain_file_within_the_limit_is_no_result(archive: bytes) -> None:
    assert read_results(archive) is None


# --- the forwarder ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _forward(*arguments: str) -> subprocess.CompletedProcess[str]:
    script = REPOSITORY / "tools/flaky_agent/forward.py"
    return subprocess.run(  # noqa: S603 - our own script
        [sys.executable, "-I", str(script), *arguments],
        capture_output=True, text=True, check=False, timeout=20,
    )  # fmt: skip


def test_the_command_reaches_a_service_through_the_forwarded_port() -> None:
    with socket.create_server(("127.0.0.1", 0)) as service:

        def answer() -> None:
            connection, _ = service.accept()
            with connection:
                # Reads to the end first: a half-closed connection must still get its answer.
                asked = b"".join(iter(lambda: connection.recv(100), b""))
                connection.sendall(asked.upper())

        threading.Thread(target=answer, daemon=True).start()
        port = _free_port()
        client = (
            f"import socket; c = socket.create_connection(('127.0.0.1', {port}));"
            "c.sendall(b'hello'); c.shutdown(socket.SHUT_WR); print(c.recv(100).decode())"
        )

        done = _forward(
            f"{port}=127.0.0.1:{service.getsockname()[1]}", "--", sys.executable, "-c", client
        )

    assert (done.stdout.strip(), done.returncode) == ("HELLO", 0)


@pytest.mark.parametrize(("code", "expected"), [("exit(3)", 3), ("os.kill(os.getpid(), 9)", 137)])
def test_the_forwarder_ends_with_the_commands_own_exit_code(code: str, expected: int) -> None:
    assert _forward("--", sys.executable, "-c", f"import os; {code}").returncode == expected


# --- the checks on CI ------------------------------------------------------------------------


def test_the_checks_on_ci_only_read_and_see_no_secret() -> None:
    text = (REPOSITORY / ".github/workflows/flaky-agent-checks.yml").read_text()
    document = yaml.safe_load(text)

    assert document["permissions"] == {"contents": "read"}
    assert not any("permissions" in job for job in document["jobs"].values())
    assert not re.search(r"secrets\.|github\.token|pull_request_target|upload-artifact", text)
    steps = [step for job in document["jobs"].values() for step in job["steps"]]
    assert not [step for step in steps if "${{" in step.get("run", "")]
    checkouts = [s for s in steps if s.get("uses", "").startswith("actions/checkout@")]
    assert all(step["with"]["persist-credentials"] is False for step in checkouts)
    uses = re.findall(r"uses: (.+)", text)
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", use) for use in uses)


@pytest.mark.parametrize("case", CASES, ids=lambda path: path.stem)
def test_a_case_still_fits_the_code_it_changes(case: Path) -> None:
    done = subprocess.run(  # noqa: S603
        ["git", "apply", "--check", str(case)],  # noqa: S607
        cwd=REPOSITORY, capture_output=True, text=True, check=False,
    )  # fmt: skip

    assert done.returncode == 0, done.stderr
