"""The container in which test code runs that nobody has read yet.

A model writes that code on a machine that also holds the model's credential. So whatever loads
a test (a run, mypy, the boundary tests) runs here, never on the machine itself:

- a new container for each run, removed after it: no process or file of one run meets the next;
- a non-root user without capabilities, on a read-only file system, with no Docker socket;
- a read-only copy of the tracked files. ``.git``, ``.env.e2e`` and anything else that git does
  not track stay outside;
- a network that reaches the services the suite uses and nothing else: not the internet, and not
  the machine;
- the E2E stack's generated settings and no other variable of this process.

Of what a run leaves, only its results file is read, as data with a size limit.

What is not new for each run is the E2E stack. A run holds the stack's own passwords, so it can
leave data, faults or scripted replies there that a later run meets. That could disturb a proof;
it reaches no credential of ours. A run can also fill the disk, which ends the night's work.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Final

from tools.e2e_stack import PROJECT, PUBLISHED_PORTS, ROOT, Stack, clean_environment

IMAGE: Final = "skyhaul-flaky-agent-tests:local"
DOCKERFILE: Final = "tools/flaky_agent/Dockerfile"
NETWORK: Final = "skyhaul-flaky-agent"
CHECKOUT: Final = "/repo"
RESULTS: Final = "/results/results.json"
USER: Final = "10001:10001"
MAX_RESULTS_BYTES: Final = 2_000_000
OUTPUT_LINES: Final = 200
MAX_OUTPUT: Final = 20_000
DOCKER_TIMEOUT: Final = 120.0
"""For a Docker command that only manages: a container's own time is given per run."""
LIMITS: Final = (
    "--user", USER,
    "--read-only",
    "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges:true",
    "--pids-limit", "4096",
    "--memory", "6g",
    "--shm-size", "1g",
    "--ulimit", "fsize=1073741824",
    "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g,mode=1777",  # noqa: S108 - inside the container
    "--volume", "/results",
    "--init",
    "--log-driver", "local", "--log-opt", "max-size=5m", "--log-opt", "max-file=1",
    "--log-opt", "compress=false",
)  # fmt: skip


class SandboxError(Exception):
    """Docker could not do what was asked. Never about a test's result."""


@dataclass(frozen=True)
class Finished:
    exit_code: int | None
    """``None`` if the run was stopped at its time limit."""
    results: bytes | None
    """The results file as the run left it: data from code nobody has read. ``None`` if there
    is none, or if it is not a plain file within the size limit."""
    output: str
    """The end of what the run printed. Not redacted."""


def copy_checkout(source: Path, target: Path) -> None:
    """The tracked files of ``source`` as they are now, edits included. No symlinks: one could
    point out of the copy."""
    listed = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "ls-files", "-z"],  # noqa: S607
        cwd=source, capture_output=True, check=True, timeout=DOCKER_TIMEOUT,
    )  # fmt: skip
    for name in listed.stdout.decode().split("\0"):
        original = source / name
        if not name or original.is_symlink() or not original.is_file():
            continue
        copy = target / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, copy)
    for path in (target, *target.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)  # the container's user must read them


def read_results(archive: bytes) -> bytes | None:
    """The one plain file in the archive that ``docker cp`` makes. A link, a folder or a device
    in its place is no result, and nothing is ever written to this machine's disk."""
    try:
        with tarfile.open(fileobj=BytesIO(archive), mode="r:") as tar:
            member = tar.next()
            if member is None or not member.isreg() or member.size > MAX_RESULTS_BYTES:
                return None
            stream = tar.extractfile(member)
            content = stream.read() if stream else b""
            return content if len(content) == member.size else None
    except tarfile.TarError:
        return None


class Sandbox:
    def __init__(self, stack: Stack | None = None, root: Path = ROOT) -> None:
        self._stack = stack or Stack()
        self._root = root
        self._env = clean_environment(os.environ)

    def settings(self) -> dict[str, str]:
        """What a run with the stack is given."""
        return self._stack.settings()

    def build(self) -> None:
        """Only from a checkout that no model has changed yet."""
        self._docker("build", "--quiet", "-f", DOCKERFILE, "-t", IMAGE, ".", timeout=900)

    @contextmanager
    def network(self) -> Iterator[None]:
        """Joins the services the suite uses to a network of their own with the containers.

        ``internal`` gives it no way out, and ``isolated`` gives this machine no address on it,
        so what listens here cannot be reached either. One at a time: the name is fixed."""
        self._remove_network()
        self._docker(
            "network", "create", "--internal",
            "--opt", "com.docker.network.bridge.gateway_mode_ipv4=isolated", NETWORK,
        )  # fmt: skip
        try:
            for service in PUBLISHED_PORTS:
                container = f"{PROJECT}-{service}-1"
                self._docker("network", "connect", "--alias", service, NETWORK, container)
            yield
        finally:
            self._remove_network()

    def run(
        self,
        command: Sequence[str],
        *,
        timeout: float,
        checkout: Path | None = None,
        with_stack: bool = True,
    ) -> Finished:
        """Runs ``command`` in a new container, on the tracked files of ``checkout``."""
        settings = self.settings() if with_stack else {}
        name = f"{NETWORK}-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory(prefix="skyhaul-flaky-") as directory:
            copy_checkout(checkout or self._root, Path(directory))
            try:
                self._docker(
                    *create_arguments(name, Path(directory), settings, command), extra=settings
                )
                self._docker("start", name)
                exit_code = self._wait(name, timeout)
                return Finished(exit_code, self._results(name), self._output(name))
            finally:
                self._docker("rm", "--force", "--volumes", name, check=False)

    def _wait(self, name: str, timeout: float) -> int | None:
        try:
            return int(self._docker("wait", name, timeout=timeout).strip())
        except subprocess.TimeoutExpired:
            self._docker("kill", name, check=False)
            return None

    def _results(self, name: str) -> bytes | None:
        limit = MAX_RESULTS_BYTES + 100_000  # the archive's own headers and padding
        with subprocess.Popen(  # noqa: S603 - no shell
            ["docker", "cp", f"{name}:{RESULTS}", "-"],  # noqa: S607
            env=self._env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as process:  # fmt: skip
            assert process.stdout is not None  # noqa: S101 - for the type checker
            archive = process.stdout.read(limit + 1)
            process.kill()
        return read_results(archive) if 0 < len(archive) <= limit else None

    def _output(self, name: str) -> str:
        return self._docker("logs", "--tail", str(OUTPUT_LINES), name, check=False)[-MAX_OUTPUT:]

    def _remove_network(self) -> None:
        listed = self._docker(
            "network", "inspect", NETWORK, "--format", "{{range .Containers}}{{.Name}} {{end}}",
            check=False, errors=False,
        )  # fmt: skip
        for container in listed.split():
            self._docker("network", "disconnect", "--force", NETWORK, container, check=False)
        self._docker("network", "rm", NETWORK, check=False)

    def _docker(
        self,
        *arguments: str,
        extra: Mapping[str, str] | None = None,
        timeout: float = DOCKER_TIMEOUT,
        check: bool = True,
        errors: bool = True,
    ) -> str:
        done = subprocess.run(  # noqa: S603 - no shell
            ["docker", *arguments],  # noqa: S607
            cwd=self._root, env={**self._env, **(extra or {})}, text=True, errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT if errors else subprocess.DEVNULL,
            check=False, timeout=timeout,
        )  # fmt: skip
        if check and done.returncode != 0:
            # Docker's own words. No argument holds a secret: settings are passed by name.
            raise SandboxError(f"docker {arguments[0]} failed: {done.stdout.strip()[-500:]}")
        return done.stdout


def create_arguments(
    name: str, checkout: Path, settings: Mapping[str, str], command: Sequence[str]
) -> list[str]:
    """``docker create`` for one run. A setting is named here and its value is passed in the
    environment of the Docker command, so none is ever on a command line."""
    network = NETWORK if settings else "none"
    forwards = [f"{host}={service}:{port}" for service, (host, port) in PUBLISHED_PORTS.items()]
    return [
        "create", "--name", name, "--network", network, *LIMITS,
        "--mount", f"type=bind,source={checkout},target={CHECKOUT},readonly",
        *(part for variable in sorted(settings) for part in ("--env", variable)),
        IMAGE, *(forwards if settings else []), "--", *command,
    ]  # fmt: skip
