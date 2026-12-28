"""The production stack's guard (tools/prod_stack.py): what may start on the demo host.

CI runs the same check on the config Compose renders from deploy/compose.prod.yaml; these tests
show that each rule refuses what it should.
"""

from __future__ import annotations

import io
import json
import os
import secrets
import stat
from pathlib import Path
from typing import Any

import pytest

from tools import prod_stack
from tools.prod_stack import ProdStackError, edge_snippet, problems, write_edge_conf

TOKEN = secrets.token_hex(32)
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "f" * 40
DIGEST = "cloudflare/cloudflared:2026.12.0@sha256:" + "c" * 64


def _own(service: str, sha: str = SHA) -> str:
    return f"ghcr.io/owner/skyhaul-{service}:{sha}"


def _config(**changes: Any) -> dict[str, Any]:
    """A resolved production config, as `docker compose config --format json` shows it."""
    services: dict[str, Any] = {
        "postgres": {"image": "postgres:16-alpine", "networks": {"default": None}},
        "rabbitmq": {"image": "rabbitmq:3.13", "networks": {"default": None, "sandbox": None}},
        "redis": {"image": "redis:7.4-alpine", "networks": {"default": None, "chat": None}},
        "migrate": {"image": _own("api"), "networks": {"default": None}},
        "broker-init": {"image": _own("api"), "networks": {"default": None}},
        "api": {
            "image": _own("api"),
            "networks": {"default": None, "sandbox": None, "chat": None, "proxy": None},
            "environment": {
                "AUTH_COOKIE_SECURE": "true",
                "SANDBOX_ENABLED": "true",
                "SANDBOX_MAX_DRONES_TOTAL": "40",
                "SANDBOX_DAILY_PER_IP": "10",
                "TRUSTED_EDGE": "cloudflare",
                "EDGE_TOKEN": TOKEN,
                "LOGIN_LIMIT_PER_IP": "",
                "TURNSTILE_SITE_KEY": "placeholder",
                "TURNSTILE_SECRET_KEY": "placeholder",
                "SIM_CONTROL_TOKEN": "placeholder",
            },
        },
        "copilot": {
            "image": _own("copilot"),
            "networks": {"chat": None, "proxy": None},
            "environment": {
                "TRUSTED_EDGE": "cloudflare",
                "EDGE_TOKEN": TOKEN,
                "COPILOT_ALLOW_UNKNOWN_COUNTRY": "false",
                "COPILOT_MODEL_URL": "https://generativelanguage.googleapis.com/v1beta/interactions",
            },
        },
        "ingestor": {"image": _own("ingestor"), "networks": {"default": None}},
        "drone-sim-demo": {
            "image": _own("drone-sim"),
            "networks": {"sandbox": None},
            "environment": {"SIM_CONTROL_TOKEN": "placeholder"},
        },
        "web": {
            "image": _own("web"),
            "networks": {"tunnel": None, "proxy": None},
            "volumes": [
                {
                    "type": "bind",
                    "source": "/etc/skyhaul/edge.conf",
                    "target": "/etc/nginx/edge.d/edge.conf",
                    "read_only": True,
                }
            ],
        },
        "cloudflared": {
            "image": DIGEST,
            "networks": {"tunnel": None},
            "environment": {"TUNNEL_TOKEN": "placeholder"},
        },
    }
    networks = {
        "default": {},
        "chat": {},
        "tunnel": {},
        "proxy": {"internal": True},
        "sandbox": {"internal": True},
    }
    return {"name": "skyhaul-prod", "services": services | changes, "networks": networks}


def _service(name: str, **changes: Any) -> dict[str, Any]:
    return _config(**{name: _config()["services"][name] | changes})


def _env(name: str, **environment: str) -> dict[str, Any]:
    service = _config()["services"][name]
    return _service(name, environment=service["environment"] | environment)


def test_the_production_config_passes() -> None:
    assert problems(_config()) == []


def test_the_rehearsals_quick_tunnel_passes_in_place_of_the_named_one() -> None:
    config = _config()
    config["services"]["cloudflared-quick"] = config["services"].pop("cloudflared") | {
        "environment": {}
    }

    assert problems(config) == []


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (
            _service("postgres", ports=[{"published": "5432", "target": 5432}]),
            "postgres publishes a port",
        ),
        (_service("api", build={"context": ".."}), "api builds its image"),
        (
            _config(**{"drone-sim": {"image": _own("drone-sim")}}),
            "drone-sim is not part of the demo",
        ),
        (_config(**{"fake-llm": {"image": "fake"}}), "fake-llm is not part of the demo"),
        (_service("api", image="skyhaul-api:local"), "api is not a registry image at a commit SHA"),
        (
            _service("web", image=_own("web", OTHER_SHA)),
            "the Skyhaul images are not all from one commit",
        ),
        (
            _service("cloudflared", image="cloudflare/cloudflared:latest"),
            "cloudflared's image is not pinned by digest",
        ),
        # The rule this stack exists for: only cloudflared may reach web (m7-deploy.md).
        (
            _service("ingestor", networks={"default": None, "tunnel": None}),
            "the tunnel network must hold web and cloudflared only",
        ),
        (
            _service("drone-sim-demo", networks={"sandbox": None, "proxy": None}),
            "the proxy network must hold web, api and copilot only",
        ),
        (
            _service("web", networks={"tunnel": None, "proxy": None, "default": None}),
            "web must be on the tunnel and proxy networks only",
        ),
        (
            _service("web", volumes=[]),
            "web must mount the edge snippet read-only at /etc/nginx/edge.d/edge.conf",
        ),
        (_env("api", AUTH_COOKIE_SECURE="false"), "api needs AUTH_COOKIE_SECURE=true"),
        (_env("api", SANDBOX_ENABLED="false"), "api needs SANDBOX_ENABLED=true"),
        (_env("api", TRUSTED_EDGE=""), "api needs TRUSTED_EDGE=cloudflare"),
        (
            _env("api", SANDBOX_MAX_DRONES_TOTAL="41"),
            "api's SANDBOX_MAX_DRONES_TOTAL must be at most 40",
        ),
        (
            _env("api", SANDBOX_DAILY_PER_IP="100000"),
            "api's SANDBOX_DAILY_PER_IP must be at most 10",
        ),
        (
            _env("api", VISITOR_DAILY_LIMIT_PER_IP="100000"),
            "api's VISITOR_DAILY_LIMIT_PER_IP must be empty",
        ),
        (_env("copilot", TRUSTED_EDGE=""), "copilot needs TRUSTED_EDGE=cloudflare"),
        (
            _env("copilot", COPILOT_ALLOW_UNKNOWN_COUNTRY="true"),
            "copilot's COPILOT_ALLOW_UNKNOWN_COUNTRY must be off",
        ),
        (
            _env("copilot", COPILOT_MODEL_URL="http://fake-llm:8200/v1beta/interactions"),
            "copilot's COPILOT_MODEL_URL must be Google's API",
        ),
        (
            _env("copilot", EDGE_TOKEN=secrets.token_hex(32)),
            "api and copilot must share one EDGE_TOKEN",
        ),
        (
            _env("api", EDGE_TOKEN="short"),  # noqa: S106 - a refused value
            "api's EDGE_TOKEN must be at least 32 letters, digits, - or _",
        ),
        (_env("cloudflared", TUNNEL_TOKEN=""), "cloudflared needs TUNNEL_TOKEN in .env"),
        # Only the API drives the simulator's control API (threat model).
        (
            _env("copilot", SIM_CONTROL_TOKEN="placeholder"),  # noqa: S106 - not a real token
            "copilot must not hold SIM_CONTROL_TOKEN",
        ),
        (
            _env("api", TURNSTILE_SECRET_KEY=""),
            "api needs TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY in .env",
        ),
    ],
)
def test_a_config_that_breaks_a_rule_is_refused(config: dict[str, Any], expected: str) -> None:
    assert expected in problems(config)


def _with_network(key: str, **network: Any) -> dict[str, Any]:
    config = _config()
    config["networks"][key] = network
    return config


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        # A second key with the tunnel's Docker name is the same network.
        (
            _with_network("edge", name="skyhaul-prod_tunnel")
            | {"services": _service("ingestor", networks={"edge": None})["services"]},
            "the tunnel network must hold web and cloudflared only",
        ),
        # Sharing web's network stack, or the host's, joins no network at all.
        (_service("ingestor", network_mode="service:web"), "ingestor sets network_mode"),
        (_service("ingestor", network_mode="host"), "ingestor sets network_mode"),
        # An external tunnel can be the network every service is on.
        (
            _with_network("tunnel", external=True, name="skyhaul-prod_default"),
            "the tunnel network is external",
        ),
        (
            _with_network("proxy", internal=True, name="other"),
            "the proxy network must be named skyhaul-prod_proxy",
        ),
    ],
)
def test_a_way_round_the_network_rule_is_refused(config: dict[str, Any], expected: str) -> None:
    """The reviewer's cases on #261, each rendered by Compose and passed by the first check."""
    assert expected in problems(config)


def test_an_unlisted_internal_network_is_refused() -> None:
    config = _config()
    config["networks"]["proxy"] = {}

    assert "the proxy network must be internal" in problems(config)


@pytest.mark.parametrize("tunnels", [(), ("cloudflared", "cloudflared-quick")])
def test_exactly_one_tunnel_must_run(tunnels: tuple[str, ...]) -> None:
    config = _config()
    tunnel = config["services"].pop("cloudflared")
    for name in tunnels:
        config["services"][name] = tunnel

    assert "exactly one of cloudflared and cloudflared-quick must run (profile)" in problems(config)


def test_no_message_holds_a_setting_value(capsys: pytest.CaptureFixture[str]) -> None:
    config = _env("copilot", EDGE_TOKEN=secrets.token_hex(32))
    leaked = config["services"]["copilot"]["environment"]["EDGE_TOKEN"]

    code = prod_stack.main(["check"], stdin=io.StringIO(json.dumps(config)))

    printed = capsys.readouterr()
    assert code == 1
    assert TOKEN not in printed.err + printed.out
    assert leaked not in printed.err + printed.out


def test_check_accepts_the_production_config(capsys: pytest.CaptureFixture[str]) -> None:
    assert prod_stack.main(["check"], stdin=io.StringIO(json.dumps(_config()))) == 0
    assert "passes every check" in capsys.readouterr().out


def test_the_edge_snippet_vouches_for_cloudflares_headers_with_the_token() -> None:
    snippet = edge_snippet(TOKEN)

    assert "set $skyhaul_client_ip $http_cf_connecting_ip;" in snippet
    assert "set $skyhaul_country $http_cf_ipcountry;" in snippet
    assert f'set $skyhaul_edge "{TOKEN}";' in snippet
    # The browser's origin is https behind Cloudflare: Socket.IO accepts it only with the scheme.
    assert "set $skyhaul_proto https;" in snippet


@pytest.mark.parametrize("token", ["", "short", 'x" ; return 200; "' + "a" * 32, "a" * 31])
def test_a_token_that_could_break_or_weaken_the_snippet_is_refused(token: str) -> None:
    with pytest.raises(ProdStackError, match="EDGE_TOKEN"):
        edge_snippet(token)


def test_the_snippet_is_readable_by_nginxs_group_only(tmp_path: Path) -> None:
    out = tmp_path / "skyhaul" / "edge.conf"

    write_edge_conf(out, TOKEN, gid=os.getgid())

    assert stat.S_IMODE(out.stat().st_mode) == 0o640
    assert out.stat().st_gid == os.getgid()
    assert out.read_text(encoding="utf-8") == edge_snippet(TOKEN)
    assert [p.name for p in out.parent.iterdir()] == ["edge.conf"]  # no temporary file left


def test_a_token_set_twice_is_refused(tmp_path: Path) -> None:
    """Compose takes the last line and a first-match reader the first: nginx's token would then
    never match, and every visitor would be one unknown client."""
    env = tmp_path / ".env"
    env.write_text(f"EDGE_TOKEN={TOKEN}\nEDGE_TOKEN={secrets.token_hex(32)}\n", encoding="utf-8")

    with pytest.raises(ProdStackError, match="set more than once"):
        prod_stack.env_value(env, "EDGE_TOKEN")


def test_on_a_mac_the_snippet_is_the_users_own(tmp_path: Path) -> None:
    out = tmp_path / "edge.conf"

    write_edge_conf(out, TOKEN, gid=None)

    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert out.read_text(encoding="utf-8") == edge_snippet(TOKEN)


def test_edge_conf_writes_the_owner_only_snippet_from_the_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(f"EDGE_TOKEN={TOKEN}\n", encoding="utf-8")
    out = tmp_path / "edge.conf"

    assert prod_stack.main(["edge-conf", str(env), str(out), "--owner-only"]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert prod_stack.main(["edge-conf", str(env), str(out), "--other"]) == 2


def test_the_token_is_read_from_its_own_line_only(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(f"JWT_SECRET=other\nEDGE_TOKEN={TOKEN}\n", encoding="utf-8")

    assert prod_stack.env_value(env, "EDGE_TOKEN") == TOKEN
    with pytest.raises(ProdStackError, match=r"TUNNEL_TOKEN is not in \.env"):
        prod_stack.env_value(env, "TUNNEL_TOKEN")


def test_a_snippet_that_cannot_be_given_to_nginx_leaves_no_copy_of_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise PermissionError("chown needs root")

    monkeypatch.setattr(os, "chown", refuse)

    with pytest.raises(PermissionError):
        write_edge_conf(tmp_path / "edge.conf", TOKEN, gid=101)
    assert list(tmp_path.iterdir()) == []
