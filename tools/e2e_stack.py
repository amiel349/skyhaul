#!/usr/bin/env python3
"""The isolated E2E stack: start it, stop it, reset it, and run a command against it.

    e2e_stack.py up       generate .env.e2e if missing, check isolation, start, create the
                          admin and the fake drones' broker user
    e2e_stack.py down     remove the containers and networks (the database stays)
    e2e_stack.py fresh    remove the containers, the E2E volumes and .env.e2e
    e2e_stack.py check    print what the resolved config publishes and creates (no secrets)
    e2e_stack.py run -- CMD...   run CMD with the E2E_* settings of the running stack

For the test framework and the CI tools it also reads the services' logs and lists the
stack's secrets, as methods only: no command prints either. Output of a container that could
hold a secret is printed only through tools/safe_output.py.

Safety rules, each covered by tests/infra_tests/test_e2e_stack.py:

- The compose project is the constant ``skyhaul-e2e``, passed with ``-p``, which beats both the
  ``name:`` in the compose files and COMPOSE_PROJECT_NAME. No argument, environment variable or
  make variable can change it, so a destructive command cannot be aimed at the dev project.
- Compose runs with a clean environment. A shell that exports the dev ``.env`` (direnv) would
  otherwise override ``--env-file`` and leak dev secrets and settings into this stack.
- Before anything starts, the resolved config must publish only the E2E ports, on 127.0.0.1,
  every volume and network must belong to this project, and an image it builds under a name of
  its own must be an E2E one.
- The visitor sandboxes are on here and nowhere else (ADR 0021): the API's manager reaches the
  stack's own simulator by its service name, with the one generated control token, and the demo
  simulator, which would consume the same command queue, is not part of the config. Messages
  name the setting, never its value.

Runs with the system python3 (standard library only). It never prints a secret.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

ROOT: Final = Path(__file__).resolve().parent.parent

PROJECT: Final = "skyhaul-e2e"
DEV_IMAGE: Final = "skyhaul-api:local"
IMAGE_PREFIX: Final = f"{PROJECT}-"
ENV_FILE: Final = ".env.e2e"
ENV_TEMPLATE: Final = "deploy/e2e.env.example"
COMPOSE_FILES: Final = ("deploy/compose.yaml", "deploy/compose.e2e.yaml")

# Host ports of deploy/compose.e2e.yaml. The dev stack's ports are listed only to be refused.
API_PORT: Final = 28000
POSTGRES_PORT: Final = 25432
RABBITMQ_PORT: Final = 25672
REDIS_PORT: Final = 26379
SIM_PORT: Final = 28100
WEB_PORT: Final = 28080
FAKE_LLM_PORT: Final = 28200
FAKE_LLM_URL: Final = "http://fake-llm:8200/v1beta/interactions"
E2E_PORTS: Final = frozenset(
    {API_PORT, POSTGRES_PORT, RABBITMQ_PORT, REDIS_PORT, SIM_PORT, WEB_PORT, FAKE_LLM_PORT}
)
DEV_PORTS: Final = frozenset({8000, 5432, 5672, 15672, 6379, 8100, 5173})
PUBLISHED_PORTS: Final = {
    "api": (API_PORT, 8000),
    "postgres": (POSTGRES_PORT, 5432),
    "rabbitmq": (RABBITMQ_PORT, 5672),
    "redis": (REDIS_PORT, 6379),
    "drone-sim": (SIM_PORT, 8100),
    "web": (WEB_PORT, 8080),
    "fake-llm": (FAKE_LLM_PORT, 8200),
}
"""The one mapping each service may publish: host port and the container's port, on 127.0.0.1
over TCP. Any other service publishes nothing."""
PortMapping = tuple[str, int, int, str]

SIM_SERVICE: Final = "drone-sim"
DEMO_SIM_SERVICE: Final = "drone-sim-demo"
SIM_CONTROL_URL: Final = f"http://{SIM_SERVICE}:8100"
"""Where the API's sandbox manager reaches the simulator: on the project's default network,
by service name. Not a host port, and never the demo simulator on its private network."""

BROKER_PASSWORD_KEY: Final = "E2E_AMQP_DRONE_PASSWORD"  # noqa: S105 - a variable name
DRONE_USER: Final = "skyhaul_e2e_drone"
"""The broker user of the framework's fake drones (``tests/infra/drones/broker.py``)."""
DRONE_PERMISSIONS: Final = (
    # configure: only queues of its own.
    r"^e2e\.drone\..*$",
    # write: its own queues (to bind them) and telemetry. Not fleet.cmd, so it cannot send a
    # command; not the default exchange, so it cannot put one straight into any queue.
    r"^(e2e\.drone\..*|fleet\.telemetry)$",
    # read: its own queues, and fleet.cmd as the source of their bindings. Not the
    # simulator's or the ingestor's queue, so it cannot take their messages.
    r"^(e2e\.drone\..*|fleet\.cmd)$",
)

# What docker itself needs from the caller's environment. Nothing else reaches compose.
PASSTHROUGH: Final = (
    "PATH",
    "HOME",
    "USER",
    "TMPDIR",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
    "XDG_RUNTIME_DIR",
    "XDG_CONFIG_HOME",
)
SERVICE_LOGS_VARIABLE: Final = "E2E_SERVICE_LOGS"
"""Set by ``run``, so that the test run knows it may read this stack's logs."""
SERVICE_LOGS_E2E_STACK: Final = "e2e-stack"
LOGGED_SERVICES: Final = ("api", "ingestor")
"""The services whose log lines a failed test gets."""
_SECRET_NAME: Final = re.compile(r"(PASSWORD|SECRET|TOKEN|API_KEY)$")
USAGE: Final = "usage: e2e_stack.py up|down|fresh|check|run -- COMMAND..."

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class StackError(Exception):
    """A refusal or failure with a message for the person running make. Never holds a value."""


def clean_environment(env: Mapping[str, str]) -> dict[str, str]:
    return {name: env[name] for name in PASSTHROUGH if name in env}


def compose_command(*args: str) -> list[str]:
    """A compose command against the E2E config files."""
    files = [part for path in COMPOSE_FILES for part in ("-f", path)]
    base = ["docker", "compose", "-p", PROJECT, "--env-file", ENV_FILE]
    return [*base, *files, "--profile", "test", *args]


def project_command(*args: str) -> list[str]:
    """A compose command that finds the project's resources by name alone. Used to destroy: it
    works without .env.e2e and cannot reach anything outside the project."""
    return ["docker", "compose", "-p", PROJECT, *args]


def isolation_problems(config: Mapping[str, Any]) -> list[str]:
    """Why a resolved compose config (``config --format json``) must not be started."""
    problems: list[str] = []
    if config.get("name") != PROJECT:
        problems.append(f"the project is {config.get('name')!r}, not {PROJECT!r}")
    for name, service in config.get("services", {}).items():
        for port in service.get("ports", []):
            published = int(port.get("published") or 0)
            if port.get("host_ip") != "127.0.0.1":
                problems.append(f"{name} publishes {published} beyond 127.0.0.1")
            if published in DEV_PORTS or published not in E2E_PORTS:
                problems.append(f"{name} publishes {published}, which is not an E2E port")
        if service.get("image") == DEV_IMAGE:
            problems.append(f"{name} uses the dev image {DEV_IMAGE}")
        elif "build" in service and not str(service.get("image", IMAGE_PREFIX)).startswith(
            IMAGE_PREFIX
        ):
            # Building under another name would replace that image with this checkout's code.
            problems.append(f"{name} builds the image {service['image']}, not an E2E one")
        if "container_name" in service:
            problems.append(f"{name} has a fixed container_name")
    for kind in ("volumes", "networks"):
        for key, resource in (config.get(kind) or {}).items():
            owned = str(resource.get("name", "")).startswith(f"{PROJECT}_")
            if resource.get("external") or not owned:
                problems.append(f"{kind[:-1]} {key} does not belong to {PROJECT}")
    return problems


def _environment(service: Mapping[str, Any]) -> Mapping[str, Any]:
    return service.get("environment") or {}


def _on(value: object) -> bool:
    """A true flag as the API reads it: ``true`` in any case, with or without spaces."""
    return str(value).strip().lower() == "true"


def _mappings(service: Mapping[str, Any]) -> set[PortMapping]:
    """The port mappings of a resolved service as (host ip, host port, container port,
    protocol). A mapping that cannot be read raises ``ValueError``."""
    found: set[PortMapping] = set()
    for port in service.get("ports", []):
        try:
            found.add(
                (
                    str(port.get("host_ip") or ""),
                    int(port.get("published") or 0),
                    int(port.get("target") or 0),
                    str(port.get("protocol") or "tcp"),
                )
            )
        except (TypeError, ValueError):
            raise ValueError("unreadable port mapping") from None
    return found


def sandbox_problems(config: Mapping[str, Any]) -> list[str]:
    """Why the visitor sandboxes of a resolved config are not set up as the E2E stack needs
    them. A message names the setting and never holds its value: the control token is in the
    config, and the URL could carry a password."""
    problems: list[str] = []
    services: Mapping[str, Any] = config.get("services", {})
    api = _environment(services.get("api", {}))
    simulator = _environment(services.get(SIM_SERVICE, {}))
    if not _on(api.get("SANDBOX_ENABLED")):
        problems.append("the API has the visitor sandboxes off, and the visitor tests need them")
    if api.get("SIM_CONTROL_URL") != SIM_CONTROL_URL:
        problems.append(f"the API's SIM_CONTROL_URL is not the E2E simulator ({SIM_CONTROL_URL})")
    if SIM_SERVICE not in services:
        problems.append(f"there is no {SIM_SERVICE} service for the sandboxes to run on")
    if DEMO_SIM_SERVICE in services:
        problems.append(f"{DEMO_SIM_SERVICE} would consume the commands of {SIM_SERVICE}")
    token = api.get("SIM_CONTROL_TOKEN")
    if not token or token != simulator.get("SIM_CONTROL_TOKEN"):
        problems.append("the API and the simulator do not share one SIM_CONTROL_TOKEN")
    for name, service in services.items():
        if name != "api" and _on(_environment(service).get("SANDBOX_ENABLED")):
            problems.append(f"{name} has the visitor sandboxes on: only the API runs them")
        expected = set()
        if name in PUBLISHED_PORTS:
            host, container = PUBLISHED_PORTS[name]
            expected = {("127.0.0.1", host, container, "tcp")}
        try:
            published = _mappings(service)
        except ValueError:
            problems.append(f"{name} has a port mapping that cannot be read")
            continue
        if published != expected:
            problems.append(f"{name} does not publish exactly its own E2E port mapping")
    return problems


def model_problems(config: Mapping[str, Any]) -> list[str]:
    """Only the fake LLM may receive a model request from the E2E stack."""
    problems: list[str] = []
    services: Mapping[str, Any] = config.get("services", {})
    model = _environment(services.get("copilot", {}))
    fake = _environment(services.get("fake-llm", {}))
    if model.get("COPILOT_MODEL_URL") != FAKE_LLM_URL:
        problems.append("Copilot does not target the fake LLM")
    if model.get("GEMINI_API_KEY") != "e2e-fake-llm":
        problems.append("Copilot must use the fake Gemini credential")
    for name, service in services.items():
        if name != "copilot" and _environment(service).get("GEMINI_API_KEY"):
            problems.append(f"{name} has an unexpected GEMINI_API_KEY")
    if len(str(fake.get("FAKE_LLM_CONTROL_TOKEN") or "")) < 32:
        problems.append("the fake LLM lacks a generated control token")
    return problems


def isolation_summary(config: Mapping[str, Any]) -> str:
    """The isolation-relevant part of a resolved config. Holds no environment values."""
    lines = [f"project: {config.get('name')}"]
    for name, service in sorted(config.get("services", {}).items()):
        for port in service.get("ports", []):
            host = f"{port.get('host_ip')}:{port.get('published')}"
            lines.append(f"port: {name} {host} -> {port.get('target')}")
    for kind in ("volumes", "networks"):
        names = sorted(str(r.get("name")) for r in (config.get(kind) or {}).values())
        lines.append(f"{kind}: {', '.join(names)}")
    images = sorted({s["image"] for s in config.get("services", {}).values() if "image" in s})
    lines.append(f"named images: {', '.join(images)}")
    services: Mapping[str, Any] = config.get("services", {})
    on = _on(_environment(services.get("api", {})).get("SANDBOX_ENABLED"))
    simulators = sorted(name for name in services if name.startswith(SIM_SERVICE))
    lines.append(f"sandboxes: {'on' if on else 'off'}, simulators: {', '.join(simulators)}")
    return "\n".join(lines)


def parse_env_file(text: str) -> dict[str, str]:
    """``KEY=VALUE`` lines of a generated env file. Never evaluated by a shell."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.lstrip().startswith("#"):
            values[name.strip()] = value.strip()
    return values


def e2e_environment(values: Mapping[str, str]) -> dict[str, str]:
    """The E2E_* variables that ``tests/infra/settings.py`` reads, for the local E2E stack."""
    try:
        database = values["POSTGRES_DB"]
        db_password = quote(values["DB_API_PASSWORD"], safe="")
        redis_password = quote(values["REDIS_PASSWORD"], safe="")
        broker_password = quote(values[BROKER_PASSWORD_KEY], safe="")
        return {
            "E2E_API_URL": f"http://127.0.0.1:{API_PORT}",
            "E2E_WEB_URL": f"http://127.0.0.1:{WEB_PORT}",
            "E2E_ADMIN_EMAIL": values["E2E_ADMIN_EMAIL"],
            "E2E_ADMIN_PASSWORD": values["E2E_ADMIN_PASSWORD"],
            # The API's own role: it has no DELETE or TRUNCATE on any table, and the tests
            # open its sessions read-only on top.
            "E2E_DATABASE_URL": (
                f"postgresql://skyhaul_api:{db_password}@127.0.0.1:{POSTGRES_PORT}/{database}"
            ),
            "E2E_REDIS_URL": f"redis://:{redis_password}@127.0.0.1:{REDIS_PORT}/0",
            "E2E_SIM_URL": f"http://127.0.0.1:{SIM_PORT}",
            "E2E_SIM_CONTROL_TOKEN": values["SIM_CONTROL_TOKEN"],
            "E2E_FAKE_LLM_URL": f"http://127.0.0.1:{FAKE_LLM_PORT}",
            "E2E_FAKE_LLM_CONTROL_TOKEN": values["FAKE_LLM_CONTROL_TOKEN"],
            # %2F: the default virtual host, "/".
            "E2E_AMQP_URL": (
                f"amqp://{DRONE_USER}:{broker_password}@127.0.0.1:{RABBITMQ_PORT}/%2F"
            ),
        }
    except KeyError as exc:
        raise _missing(exc.args[0]) from None


def _rabbitmqctl(*args: str) -> list[str]:
    return compose_command("exec", "-T", "rabbitmq", "rabbitmqctl", *args)


def _missing(name: str) -> StackError:
    return StackError(f"{ENV_FILE} has no {name}; run 'make e2e-up FRESH=1' to generate it again")


class Stack:
    def __init__(
        self,
        root: Path = ROOT,
        runner: Runner = subprocess.run,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._root = root
        self._runner = runner
        self._env = clean_environment(os.environ if env is None else env)

    @property
    def env_file(self) -> Path:
        return self._root / ENV_FILE

    def up(self) -> None:
        self._ensure_env_file()
        self.verify()
        self._run(compose_command("up", "-d", "--build", "--wait"))
        # A run, not part of `up --wait`: --wait treats a one-shot that exited as a failure.
        self._create_admin()
        self.ensure_drone_user()
        print(
            f"The E2E stack is up: project {PROJECT}, web UI on http://127.0.0.1:{WEB_PORT}, "
            f"API on http://127.0.0.1:{API_PORT}."
        )

    def _create_admin(self) -> None:
        # Captured: it runs with the admin's password, so what it prints is checked first.
        command = compose_command("--profile", "e2e-admin", "run", "--rm", "e2e-admin")
        done = self._run(command, capture=True, check=False)
        if done.returncode != 0:
            _print_checked(f"{done.stdout}\n{done.stderr}", self.secret_values())
            raise StackError(f"command failed ({done.returncode}): {' '.join(command)}")

    def secret_values(self) -> tuple[str, ...]:
        """Every generated secret of this stack, for redactors and leak checks. Never print."""
        self.require_env_file()
        values = parse_env_file(self.env_file.read_text())
        return tuple(v for name, v in values.items() if v and _SECRET_NAME.search(name))

    def service_logs(self, since: str, timeout: float) -> str:
        """The raw, unchecked log lines of the API and the ingestor since ``since``."""
        self.require_env_file()
        command = compose_command(
            "logs", "--no-color", "--no-log-prefix", "--since", since, *LOGGED_SERVICES
        )
        done = self._run(command, capture=True, timeout=timeout)
        # The API logs to stdout and the ingestor to stderr; compose keeps them apart.
        return f"{done.stdout}\n{done.stderr}"

    def all_logs(self, lines: int) -> str:
        """The raw, unchecked last lines of every container, for a stack that did not start."""
        self.require_env_file()
        command = compose_command("logs", "--no-color", "--tail", str(lines))
        done = self._run(command, capture=True)
        return f"{done.stdout}\n{done.stderr}"

    def ensure_drone_user(self) -> None:
        """Create the fake drones' broker user, or give it the current password. RabbitMQ
        keeps nothing between restarts, so every ``up`` does this. The password goes over
        standard input: never on a command line, where other processes and the message of a
        failed command would show it."""
        password = self._env_value(BROKER_PASSWORD_KEY)
        listed = self._run(
            _rabbitmqctl("--quiet", "list_users", "--formatter", "json"), capture=True
        )
        exists = any(user.get("user") == DRONE_USER for user in json.loads(listed.stdout))
        action = "change_password" if exists else "add_user"
        self._run(_rabbitmqctl(action, DRONE_USER), stdin=f"{password}\n", capture=True)
        self._run(
            _rabbitmqctl("set_permissions", "-p", "/", DRONE_USER, *DRONE_PERMISSIONS),
            capture=True,
        )

    def down(self) -> None:
        self._run(project_command("down", "--remove-orphans"))

    def fresh(self) -> None:
        """Delete the E2E database and its secrets; the next ``up`` generates new ones."""
        self._run(project_command("down", "--volumes", "--remove-orphans"))
        self.env_file.unlink(missing_ok=True)

    def verify(self) -> dict[str, Any]:
        """The resolved config, refused unless isolated. It holds the secrets: it is parsed in
        memory and never printed."""
        command = compose_command("--profile", "e2e-admin", "config", "--format", "json")
        config: dict[str, Any] = json.loads(self._run(command, capture=True).stdout)
        problems = [*isolation_problems(config), *sandbox_problems(config), *model_problems(config)]
        if problems:
            raise StackError("the E2E stack is not isolated: " + "; ".join(problems))
        return config

    def settings(self) -> dict[str, str]:
        self.require_env_file()
        return e2e_environment(parse_env_file(self.env_file.read_text()))

    def _env_value(self, name: str) -> str:
        value = parse_env_file(self.env_file.read_text()).get(name)
        if not value:
            raise _missing(name)
        return value

    def require_env_file(self) -> None:
        if not self.env_file.exists():
            raise StackError(f"no {ENV_FILE}: run 'make e2e-up' first")

    def _ensure_env_file(self) -> None:
        if self.env_file.exists():
            return
        if self._volume_exists():
            raise StackError(
                f"the E2E database exists but {ENV_FILE} does not, so its passwords are unknown "
                "(was the stack started from another checkout?). Run 'make e2e-up FRESH=1'."
            )
        self._run(["bash", "scripts/gen-env.sh", ENV_FILE, ENV_TEMPLATE])

    def _volume_exists(self) -> bool:
        label = f"label=com.docker.compose.project={PROJECT}"
        done = self._run(["docker", "volume", "ls", "--quiet", "--filter", label], capture=True)
        return bool(done.stdout.strip())

    def _run(
        self,
        command: Sequence[str],
        *,
        capture: bool = False,
        stdin: str | None = None,
        check: bool = True,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        done = self._runner(
            list(command),
            cwd=self._root,
            env=self._env,
            text=True,
            errors="replace",
            capture_output=capture,
            input=stdin,
            check=False,
            timeout=timeout,
        )
        if check and done.returncode != 0:
            # Only the words of the command: no argument ever holds a secret.
            raise StackError(f"command failed ({done.returncode}): {' '.join(command)}")
        return done


def _print_checked(text: str, secrets: Sequence[str]) -> None:
    # Imported here: only this path needs it, and the script's own folder is not the root.
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    from tools.safe_output import print_checked

    print_checked(text, secrets)


def require_ready(*urls: str) -> None:
    for url in urls:
        try:
            with urllib.request.urlopen(url, timeout=5):  # noqa: S310 - local URL
                pass
        except (urllib.error.URLError, OSError):
            raise StackError(
                f"the E2E stack is not up: no answer from {url}. Run 'make e2e-up' first."
            ) from None


def main(argv: Sequence[str]) -> int:
    action, rest = (argv[0], list(argv[1:])) if argv else ("", [])
    stack = Stack()
    actions: dict[str, Callable[[], None]] = {
        "up": stack.up,
        "down": stack.down,
        "fresh": stack.fresh,
        "check": lambda: _check(stack),
    }
    try:
        if action == "run" and rest[:1] == ["--"] and len(rest) > 1:
            settings = stack.settings()
            require_ready(f"{settings['E2E_API_URL']}/readyz", settings["E2E_WEB_URL"])
            # The stack's settings win over anything the shell exported.
            logs = {SERVICE_LOGS_VARIABLE: SERVICE_LOGS_E2E_STACK}
            environment = {**os.environ, **settings, **logs}
            environment.pop("GEMINI_API_KEY", None)
            os.execvpe(rest[1], rest[1:], environment)  # noqa: S606
        if action not in actions or rest:
            print(USAGE, file=sys.stderr)
            return 2
        actions[action]()
    except StackError as exc:
        print(f"e2e-stack: {exc}", file=sys.stderr)
        return 1
    return 0


def _check(stack: Stack) -> None:
    stack.require_env_file()
    print(isolation_summary(stack.verify()))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
