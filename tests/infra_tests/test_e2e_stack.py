"""The safety rules of tools/e2e_stack.py, without Docker."""

from __future__ import annotations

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
