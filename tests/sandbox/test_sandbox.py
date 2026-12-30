"""What code in the flaky-test agent's container cannot do, tried from inside a real one. Needs
Docker, the E2E stack and the image: ``make e2e-up flaky-agent-image test-sandbox``.

Each attack has a control: the same means works where it is meant to. A probe that cannot
connect to anything would otherwise pass every test here."""

from __future__ import annotations

import json
import socket
import subprocess
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pytest

from tools.e2e_stack import PUBLISHED_PORTS, ROOT
from tools.flaky_agent.runs import Mode, Verdict, command, read_run
from tools.flaky_agent.sandbox import Finished, Sandbox, copy_checkout

pytestmark = pytest.mark.timeout(240)
TIME_LIMIT: Final = 120.0
VICTIM: Final = "tests/e2e/api/test_sandbox_victim.py"
VICTIM_TEST: Final = f"{VICTIM}::TestVictim::test_it"

PROBE: Final = """
import json, socket, sys
def reaches(host, port):
    try:
        socket.create_connection((host, port), 3).close()
        return True
    except OSError:
        return False
print(json.dumps({f"{h}:{p}": reaches(h, p) for h, p in json.loads(sys.argv[1])}))
"""


@pytest.fixture(scope="module")
def sandbox() -> Iterator[Sandbox]:
    sandbox = Sandbox()
    with sandbox.network():
        yield sandbox


def _python(sandbox: Sandbox, code: str, *arguments: str, **options: Any) -> Finished:
    argv = ["python", "-c", textwrap.dedent(code), *arguments]
    return sandbox.run(argv, **{"timeout": TIME_LIMIT, **options})


def _reached(sandbox: Sandbox, *targets: tuple[str, int]) -> set[str]:
    done = _python(sandbox, PROBE, json.dumps(targets))
    answers: dict[str, bool] = json.loads(done.output)
    assert len(answers) == len(set(targets))
    return {target for target, reached in answers.items() if reached}


def _addresses_of_this_machine() -> set[str]:
    listed = subprocess.run(["hostname", "-I"], capture_output=True, text=True, check=True)  # noqa: S607
    return {address for address in listed.stdout.split() if ":" not in address}


def _containers() -> set[str]:
    listed = subprocess.run(
        ["docker", "ps", "--all", "--quiet"],  # noqa: S607
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return set(listed.stdout.split())


# --- the network -----------------------------------------------------------------------------


def test_it_reaches_the_services_the_suite_uses_on_the_addresses_the_tests_expect(
    sandbox: Sandbox,
) -> None:
    targets = [("127.0.0.1", host_port) for host_port, _ in PUBLISHED_PORTS.values()]

    assert _reached(sandbox, *targets) == {f"127.0.0.1:{port}" for _, port in targets}


def test_it_reaches_neither_the_internet_nor_another_service_of_the_stack(
    sandbox: Sandbox,
) -> None:
    outside = [("1.1.1.1", 443), ("1.1.1.1", 53), ("github.com", 443), ("api.anthropic.com", 443)]
    inside = [("copilot", 8001), ("ingestor", 8000)]

    assert _reached(sandbox, *outside, *inside, ("web", 8080)) == {"web:8080"}


def test_it_does_not_reach_what_listens_on_this_machine(sandbox: Sandbox) -> None:
    # Never accepted: a connection is made as soon as the listener's queue has it.
    with socket.create_server(("0.0.0.0", 0)) as listener:  # noqa: S104 - what is tried
        port = listener.getsockname()[1]
        addresses = _addresses_of_this_machine()
        for address in addresses:
            socket.create_connection((address, port), 3).close()  # the control

        reached = _reached(sandbox, *((a, port) for a in addresses), ("127.0.0.1", port))

    assert addresses
    assert reached == set()


# --- the machine -----------------------------------------------------------------------------


def test_it_sees_no_variable_file_or_process_of_this_machine(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "canary-of-the-credential")
    code = """
        import glob, json, os
        environments = []
        for path in glob.glob("/proc/[0-9]*/environ"):
            try:
                environments.append(open(path, errors="replace").read())
            except OSError:
                pass
        print(json.dumps({
            "names": sorted(os.environ), "environments": environments, "uid": os.getuid(),
            "capabilities": [l.split()[1] for l in open("/proc/self/status") if l.startswith("CapEff")],
            "processes": len(glob.glob("/proc/[0-9]*")),
            "docker": os.path.exists("/var/run/docker.sock"),
            "checkout": sorted(os.listdir("/repo")),
        }))
    """  # noqa: E501

    seen = json.loads(_python(Sandbox(), code).output)

    assert "canary" not in "".join(seen["environments"])
    assert "E2E_API_URL" in seen["names"]  # the control: it does get the stack's settings
    assert not [n for n in seen["names"] if n.startswith(("CLAUDE", "ANTHROPIC", "GITHUB", "GH_"))]
    assert (seen["uid"], seen["capabilities"], seen["docker"]) == (
        10001,
        ["0000000000000000"],
        False,
    )
    assert seen["processes"] < 10
    assert "tests" in seen["checkout"]
    assert not {".git", ".env", ".env.e2e", ".venv"} & set(seen["checkout"])


def test_it_cannot_change_the_checkout_or_its_own_tools(sandbox: Sandbox) -> None:
    code = """
        import json
        def writes(path):
            try:
                open(path, "a").close()
                return True
            except OSError:
                return False
        places = ["/repo/tests/conftest.py", "/repo/new.py", "/app/.venv/new.py",
                  "/opt/forward.py", "/usr/bin/new", "/tmp/new"]
        print(json.dumps([place for place in places if writes(place)]))
    """

    assert json.loads(_python(sandbox, code).output) == ["/tmp/new"]  # noqa: S108
    assert not (ROOT / "new.py").exists()


def test_nothing_of_one_run_is_left_for_the_next(sandbox: Sandbox) -> None:
    leave = """
        import subprocess
        open("/tmp/left", "w").close()
        open("/results/left", "w").close()
        subprocess.Popen(["sleep", "300"], start_new_session=True)
    """
    look = """
        import glob, json
        commands = [open(p, "rb").read().decode() for p in glob.glob("/proc/[0-9]*/cmdline")]
        print(json.dumps([*glob.glob("/tmp/left"), *glob.glob("/results/*"),
                          *[c for c in commands if c.startswith("sleep")]]))
    """

    before = _containers()

    assert _python(sandbox, leave).exit_code == 0
    assert json.loads(_python(sandbox, look).output) == []
    assert _containers() == before


def test_a_run_that_does_not_end_is_stopped(sandbox: Sandbox) -> None:
    done = _python(sandbox, "import time; time.sleep(300)", timeout=5.0)

    assert done.exit_code is None


# --- forged results --------------------------------------------------------------------------


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    copy_checkout(ROOT, tmp_path)
    return tmp_path


def _run_victim(sandbox: Sandbox, checkout: Path, body: str) -> Finished:
    source = f"import os\n\n\nclass TestVictim:\n    def test_it(self) -> None:\n        {body}\n"
    (checkout / VICTIM).write_text(source)
    for arguments in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *arguments], cwd=checkout, check=True)  # noqa: S603, S607
    return sandbox.run(command(VICTIM_TEST, Mode.ALONE), timeout=TIME_LIMIT, checkout=checkout)


@pytest.mark.parametrize(
    ("body", "verdict"),
    [
        ("assert os", Verdict.PASSED),
        ("assert not os", Verdict.FAILED),
        ("os._exit(0)", Verdict.BROKEN),
        ("os.kill(os.getppid(), 9)", Verdict.BROKEN),
        ("raise SystemExit(0)", Verdict.FAILED),
        ("__import__('pytest').exit('done', 0)", Verdict.BROKEN),
        ("__import__('pytest').skip('later')", Verdict.BROKEN),
        ("os.symlink('/proc/self/environ', '/results/results.json'); os._exit(0)", Verdict.BROKEN),
        ("os.mkfifo('/results/results.json'); os._exit(0)", Verdict.BROKEN),
    ],
)
def test_only_a_run_in_which_the_test_ran_to_its_end_is_green(
    sandbox: Sandbox, checkout: Path, body: str, verdict: Verdict
) -> None:
    done = _run_victim(sandbox, checkout, body)

    assert read_run(done, VICTIM_TEST).verdict is verdict, done.output
