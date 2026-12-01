"""The safety rules of tools/e2e_stack.py, without Docker."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools import e2e_stack
from tools.e2e_stack import PROJECT, Stack, StackError, isolation_problems

# What a developer's shell may export (direnv with the dev .env, an agent, an earlier command).
HOSTILE_SHELL = {
    "PATH": "/usr/bin",
    "HOME": "/home/dev",
    "COMPOSE_PROJECT_NAME": "skyhaul",
    "COMPOSE_FILE": "deploy/compose.yaml",
    "POSTGRES_PASSWORD": "dev-password",
    "SANDBOX_ENABLED": "true",
}


class FakeDocker:
    def __init__(self, *, volumes: str = "") -> None:
        self.volumes = volumes
        self.commands: list[list[str]] = []
        self.environments: list[dict[str, str]] = []

    def __call__(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        self.environments.append(options["env"])
        stdout = self.volumes if command[:3] == ["docker", "volume", "ls"] else ""
        return subprocess.CompletedProcess(command, 0, stdout=stdout)


def _project_of(command: Sequence[str]) -> str:
    assert command.count("-p") == 1
    return command[command.index("-p") + 1]


@pytest.mark.parametrize("action", ["down", "fresh"])
def test_destructive_commands_can_only_name_the_e2e_project(action: str, tmp_path: Path) -> None:
    docker = FakeDocker()

    getattr(Stack(root=tmp_path, runner=docker, env=HOSTILE_SHELL), action)()

    (command,) = docker.commands
    assert command[:4] == ["docker", "compose", "-p", "skyhaul-e2e"]
    assert _project_of(command) == PROJECT
    # By name alone: no compose file or env file can pull another project's resources in.
    assert not {"-f", "--env-file"} & set(command)
    assert ("--volumes" in command) is (action == "fresh")


def test_fresh_removes_the_e2e_secrets_and_no_other_env_file(tmp_path: Path) -> None:
    for name in (".env", ".env.dev", ".env.e2e"):
        (tmp_path / name).write_text("X=1\n")

    Stack(root=tmp_path, runner=FakeDocker(), env={}).fresh()

    assert sorted(p.name for p in tmp_path.iterdir()) == [".env", ".env.dev"]


def test_compose_gets_none_of_the_shells_settings(tmp_path: Path) -> None:
    docker = FakeDocker()

    Stack(root=tmp_path, runner=docker, env=HOSTILE_SHELL).down()

    assert docker.environments == [{"PATH": "/usr/bin", "HOME": "/home/dev"}]


def test_a_kept_database_without_its_secrets_is_refused(tmp_path: Path) -> None:
    docker = FakeDocker(volumes="skyhaul-e2e_pgdata\n")

    with pytest.raises(StackError, match="FRESH=1"):
        Stack(root=tmp_path, runner=docker, env={}).up()

    assert all("up" not in command for command in docker.commands)


def _config(**changes: Any) -> dict[str, Any]:
    port = {"host_ip": "127.0.0.1", "published": "28000", "target": 8000}
    config: dict[str, Any] = {
        "name": "skyhaul-e2e",
        "services": {"api": {"image": "skyhaul-e2e-api:local", "ports": [port]}},
        "volumes": {"pgdata": {"name": "skyhaul-e2e_pgdata"}},
        "networks": {"default": {"name": "skyhaul-e2e_default"}},
    }
    return config | changes


def _api(**service: Any) -> dict[str, Any]:
    return {"services": {"api": service}}


def test_an_isolated_config_has_no_problems() -> None:
    assert isolation_problems(_config()) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "skyhaul"},
        _api(ports=[{"host_ip": "127.0.0.1", "published": "8000"}]),
        _api(ports=[{"host_ip": "127.0.0.1", "published": "5432"}]),
        _api(ports=[{"host_ip": "0.0.0.0", "published": "28000"}]),  # noqa: S104
        _api(ports=[{"published": "28000"}]),
        _api(ports=[{"host_ip": "127.0.0.1"}]),
        _api(image="skyhaul-api:local"),
        _api(image="skyhaul-web:local", build={"context": "."}),
        _api(image="nginx:latest", build={"context": "."}),
        _api(container_name="api"),
        {"volumes": {"pgdata": {"name": "skyhaul_pgdata"}}},
        {"volumes": {"pgdata": {"name": "skyhaul-e2e_pgdata", "external": True}}},
        {"networks": {"default": {"name": "skyhaul_default"}}},
    ],
)
def test_a_config_that_could_touch_the_dev_stack_is_refused(changes: dict[str, Any]) -> None:
    assert isolation_problems(_config(**changes))


@pytest.mark.parametrize(
    "service",
    [
        {"image": "skyhaul-e2e-web:local", "build": {"context": "."}},
        {"build": {"context": "."}},  # compose names the image after the project
        {"image": "postgres:16-alpine"},  # pulled, never built over
    ],
)
def test_an_image_that_cannot_replace_another_stacks_is_accepted(service: dict[str, Any]) -> None:
    assert isolation_problems(_config(services={"web": service})) == []


def _overlay() -> dict[str, Any]:
    class _Loader(yaml.SafeLoader):
        pass

    # Compose's own tag; its value is an ordinary list.
    _Loader.add_constructor(
        "!override",
        lambda loader, node: loader.construct_sequence(node),  # type: ignore[arg-type]
    )
    text = (e2e_stack.ROOT / "deploy/compose.e2e.yaml").read_text()
    loaded: dict[str, Any] = yaml.load(text, Loader=_Loader)  # noqa: S506 - a SafeLoader
    return loaded


def test_the_web_container_is_locked_down_like_the_other_services() -> None:
    web = _overlay()["services"]["web"]
    dockerfile = (e2e_stack.ROOT / "deploy/web/Dockerfile").read_text().splitlines()

    assert (web["read_only"], web["cap_drop"], web["tmpfs"]) == (True, ["ALL"], ["/tmp"])  # noqa: S108
    assert web["security_opt"] == ["no-new-privileges:true"]
    assert "USER 101" in dockerfile
    bases = [line.split()[1] for line in dockerfile if line.startswith("FROM ")]
    assert all(re.search(r":\d+\.\d+\.\d+-alpine\d+\.\d+$", base) for base in bases)


def test_the_web_build_context_is_an_allow_list_without_env_files() -> None:
    ignore = (e2e_stack.ROOT / "deploy/web/Dockerfile.dockerignore").read_text().splitlines()
    rules = [line for line in ignore if line and not line.startswith("#")]

    assert rules[0] == "*"
    assert [r for r in rules if r.startswith("!")] == [
        "!web",
        "!contracts/ts",
        "!contracts/geo",
        "!contracts/openapi",
        "!contracts/schemas",
        "!deploy/web/nginx.conf",
    ]
    assert {"**/.env", "**/.env.*"} <= set(rules)


@pytest.mark.parametrize("location", ["/api/", "/socket.io/"])
def test_the_proxy_keeps_the_browsers_host_and_drops_forwarding_claims(location: str) -> None:
    conf = (e2e_stack.ROOT / "deploy/web/nginx.conf").read_text()

    block = conf.split(f"location {location}")[1].split("}")[0]

    assert "proxy_set_header Host $http_host;" in block
    assert "proxy_set_header Origin" not in block
    for header in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto"):
        assert f'proxy_set_header {header} "";' in block


def test_no_e2e_port_is_a_dev_port() -> None:
    assert not e2e_stack.E2E_PORTS & e2e_stack.DEV_PORTS


def test_the_overlay_publishes_exactly_the_ports_the_tool_allows() -> None:
    overlay = (e2e_stack.ROOT / "deploy/compose.e2e.yaml").read_text()

    published = {int(line.split(":")[1]) for line in overlay.splitlines() if '"127.0.0.1:' in line}

    assert published == e2e_stack.E2E_PORTS


def test_the_test_settings_point_at_the_e2e_ports_and_quote_passwords() -> None:
    values = e2e_stack.parse_env_file(
        "# comment=no\nPOSTGRES_DB=skyhaul\nDB_API_PASSWORD=a/b@c\nREDIS_PASSWORD=r\n"
        "E2E_ADMIN_EMAIL=a@example.com\nE2E_ADMIN_PASSWORD=p\nSIM_CONTROL_TOKEN=t\n"
        "E2E_AMQP_DRONE_PASSWORD=q#r\n"
    )

    found = e2e_stack.e2e_environment(values)

    assert found["E2E_API_URL"] == "http://127.0.0.1:28000"
    assert found["E2E_WEB_URL"] == "http://127.0.0.1:28080"
    assert found["E2E_DATABASE_URL"] == "postgresql://skyhaul_api:a%2Fb%40c@127.0.0.1:25432/skyhaul"
    assert found["E2E_REDIS_URL"] == "redis://:r@127.0.0.1:26379/0"


def test_an_incomplete_env_file_says_how_to_regenerate_it() -> None:
    with pytest.raises(StackError, match="FRESH=1"):
        e2e_stack.e2e_environment({})


@pytest.mark.parametrize("argv", [[], ["destroy"], ["down", "-p", "skyhaul"], ["fresh", "skyhaul"]])
def test_the_command_line_takes_no_project_or_extra_argument(argv: list[str]) -> None:
    assert e2e_stack.main(argv) == 2


# --- the visitor sandboxes (ADR 0021) ----------------------------------------------------

TOKEN = "planted-control-token-0123456789abcdef"  # noqa: S105 - a stand-in, never a real token
OTHER_TOKEN = "another-planted-token-0123456789abcd"  # noqa: S105


def _published(port: int) -> list[dict[str, Any]]:
    return [{"host_ip": "127.0.0.1", "published": str(port), "target": 1}]


def _sandbox_config(**changes: Any) -> dict[str, Any]:
    """The resolved config as `docker compose config --format json` shows the E2E stack."""
    services: dict[str, Any] = {
        "api": {
            "image": "skyhaul-e2e-api:local",
            "environment": {
                "SANDBOX_ENABLED": "true",
                "SIM_CONTROL_URL": e2e_stack.SIM_CONTROL_URL,
                "SIM_CONTROL_TOKEN": TOKEN,
            },
            "ports": _published(e2e_stack.API_PORT),
        },
        "drone-sim": {
            "environment": {"SIM_CONTROL_TOKEN": TOKEN},
            "ports": _published(e2e_stack.SIM_PORT),
        },
        "postgres": {"ports": _published(e2e_stack.POSTGRES_PORT)},
        "web": {"ports": _published(e2e_stack.WEB_PORT)},
        "ingestor": {"environment": {"COMMAND_TIMEOUT_S": "3"}},
    }
    return {"name": "skyhaul-e2e", "services": services | changes}


def _with_api(**environment: str) -> dict[str, Any]:
    api = _sandbox_config()["services"]["api"]
    return _sandbox_config(api=api | {"environment": api["environment"] | environment})


def test_a_stack_with_sandboxes_on_and_served_by_its_own_simulator_has_no_sandbox_problems() -> (
    None
):
    assert e2e_stack.sandbox_problems(_sandbox_config()) == []


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        (_with_api(SANDBOX_ENABLED="false"), "sandboxes off"),
        (_with_api(SIM_CONTROL_URL="http://drone-sim-demo:8100"), "not the E2E simulator"),
        (_with_api(SIM_CONTROL_URL="http://127.0.0.1:28100"), "not the E2E simulator"),
        (_with_api(SIM_CONTROL_URL="http://user:pw@drone-sim:8100"), "not the E2E simulator"),
        (_with_api(SIM_CONTROL_TOKEN=""), "do not share one SIM_CONTROL_TOKEN"),
        (_with_api(SIM_CONTROL_TOKEN=OTHER_TOKEN), "do not share one SIM_CONTROL_TOKEN"),
        (
            _sandbox_config(**{"drone-sim-demo": {"environment": {"SIM_CONTROL_TOKEN": TOKEN}}}),
            "would consume the commands",
        ),
        (
            _sandbox_config(ingestor={"environment": {"SANDBOX_ENABLED": "true"}}),
            "ingestor has the visitor sandboxes on",
        ),
        (
            _sandbox_config(ingestor={"ports": _published(28001)}),
            "ingestor publishes a port",
        ),
        (
            _sandbox_config(redis={"ports": _published(e2e_stack.API_PORT)}),
            "redis publishes a port",
        ),
    ],
)
def test_a_stack_whose_sandboxes_are_not_set_up_for_the_e2e_simulator_is_refused(
    config: dict[str, Any], problem: str
) -> None:
    problems = e2e_stack.sandbox_problems(config)

    assert any(problem in line for line in problems), problems


def test_a_stack_without_its_simulator_is_refused() -> None:
    config = _sandbox_config()
    del config["services"]["drone-sim"]

    assert any("no drone-sim service" in p for p in e2e_stack.sandbox_problems(config))


def test_no_message_or_summary_of_the_guard_holds_a_setting_value() -> None:
    config = _with_api(SIM_CONTROL_URL="http://user:planted-password@drone-sim-demo:8100")
    config["services"]["web"]["environment"] = {"SANDBOX_ENABLED": "true"}
    config["services"]["drone-sim"]["environment"]["SIM_CONTROL_TOKEN"] = OTHER_TOKEN

    shown = "\n".join([*e2e_stack.sandbox_problems(config), e2e_stack.isolation_summary(config)])

    assert shown
    for value in ("planted-password", OTHER_TOKEN, TOKEN, "user:"):
        assert value not in shown


def test_the_summary_says_whether_the_sandboxes_are_on_and_which_simulators_exist() -> None:
    summary = e2e_stack.isolation_summary(_sandbox_config())

    assert "sandboxes: on, simulators: drone-sim" in summary.splitlines()


def test_verify_refuses_to_start_a_stack_whose_sandboxes_are_off(tmp_path: Path) -> None:
    config = _with_api(SANDBOX_ENABLED="false")

    def docker(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        shown = json.dumps(config) if "config" in command else ""
        return subprocess.CompletedProcess(command, 0, stdout=shown)

    with pytest.raises(StackError, match="visitor sandboxes off") as refused:
        Stack(root=tmp_path, runner=docker, env={}).verify()

    assert TOKEN not in str(refused.value)


def test_the_overlay_turns_the_sandboxes_on_for_the_e2e_simulator_and_nothing_else() -> None:
    services = _overlay()["services"]
    api = services["api"]

    assert api["environment"]["SANDBOX_ENABLED"] == "true"
    assert api["environment"]["SIM_CONTROL_URL"] == e2e_stack.SIM_CONTROL_URL
    # The token is the stack's generated one, from compose.yaml: the overlay has no copy.
    assert "SIM_CONTROL_TOKEN" not in api["environment"]
    assert e2e_stack.SIM_SERVICE in api["depends_on"]
    assert e2e_stack.DEMO_SIM_SERVICE not in services


def test_only_the_e2e_overlay_turns_the_sandboxes_on() -> None:
    """Dev, the demo and a plain `docker compose up` read compose.yaml: it keeps them off."""
    base = yaml.safe_load((e2e_stack.ROOT / "deploy/compose.yaml").read_text())
    api = base["services"]["api"]["environment"]
    turned_on = {
        path.name
        for path in (e2e_stack.ROOT / "deploy").glob("compose*.yaml")
        if re.search(r"SANDBOX_ENABLED:\s*\"?true", path.read_text())
    }

    assert api["SANDBOX_ENABLED"] == "${SANDBOX_ENABLED:-false}"
    assert api["SIM_CONTROL_URL"] == "${SANDBOX_SIM_URL:-http://drone-sim-demo:8100}"
    assert turned_on == {"compose.e2e.yaml"}
