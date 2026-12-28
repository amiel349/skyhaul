#!/usr/bin/env python3
"""The public demo's production stack (ADR 0027): the checks before it starts.

    prod_stack.py check          read `docker compose config --format json` of the production
                                 overlay on stdin; exit 1 with the problems if it must not start
    prod_stack.py edge-conf ENV OUT [--owner-only]
                                 write nginx's trusted-edge snippet to OUT from EDGE_TOKEN in
                                 the env file ENV, readable by nginx's group only (run with sudo);
                                 --owner-only: the user's own, mode 600 (Docker Desktop on a Mac)

`make prod-up` runs both before every start, and CI runs `check` on the same rendered config, so
the overlay cannot drift from the rules below without a red build:

- Nothing is published on the host, and nothing is built: every Skyhaul image is from one tag.
- Only cloudflared reaches web. nginx vouches for the CF-* headers that reach it, so web shares
  the `tunnel` network with cloudflared alone and the internal `proxy` network with api and
  copilot alone (docs/architecture/m7-deploy.md).
- The demo's settings: Secure cookies, sandboxes on with at most 40 drones, the human check's
  two keys behind the named tunnel, the trusted edge in
  the API and the copilot with one token, unknown countries refused Gemini, the real model, and
  none of the E2E stack's raised limits. No test service is part of the stack.

Runs with the system python3 (standard library only). Messages name a setting, never its value.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

PROJECT: Final = "skyhaul-prod"
TUNNELS: Final = ("cloudflared", "cloudflared-quick")
STORES: Final = ("postgres", "rabbitmq", "redis")
OWN: Final = ("migrate", "broker-init", "api", "copilot", "ingestor", "drone-sim-demo", "web")
TUNNEL_MEMBERS: Final = frozenset({"web"})
TURNSTILE_KEYS: Final = ("TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY")
PROXY_MEMBERS: Final = frozenset({"web", "api", "copilot"})
# The simulator's control token: the API's sandbox manager uses it, the demo simulator checks it.
CONTROL_TOKEN_HOLDERS: Final = frozenset({"api", "drone-sim-demo"})
EDGE_CONF_TARGET: Final = "/etc/nginx/edge.d/edge.conf"
MAX_DRONES: Final = 40
MODEL_URL: Final = "https://generativelanguage.googleapis.com/"
# Empty keeps the product's limits; the E2E stack raises them (compose.e2e.yaml).
RAISED_LIMITS: Final = (
    "LOGIN_LIMIT_PER_IP_EMAIL",
    "LOGIN_LIMIT_PER_IP",
    "SESSION_LIMIT_PER_IP",
    "VISITOR_LIMIT_PER_IP",
    "VISITOR_DAILY_LIMIT_PER_IP",
    "FEEDBACK_DAILY_LIMIT_PER_IP",
)
SANDBOX_DAILY_MAX: Final = 10
_OWN_IMAGE: Final = re.compile(r".+/skyhaul-[a-z-]+:(?P<tag>[0-9a-f]{40})")
_TOKEN: Final = re.compile(r"[A-Za-z0-9_-]{32,}")
NGINX_GID: Final = 101  # the nginx-unprivileged image's group


class ProdStackError(Exception):
    """The production stack must not start as configured."""


def problems(config: Mapping[str, Any]) -> list[str]:
    """Why a resolved production config must not start. Empty when it may."""
    services: Mapping[str, Any] = config.get("services") or {}
    found = (
        ([] if config.get("name") == PROJECT else [f"the project is not {PROJECT}"])
        + _service_problems(services)
        + _image_problems(services)
        + _network_problems(config, services)
        + _setting_problems(services)
    )
    return found


def _service_problems(services: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    tunnels = [name for name in TUNNELS if name in services]
    if len(tunnels) != 1:
        found.append("exactly one of cloudflared and cloudflared-quick must run (profile)")
    expected = {*STORES, *OWN, *tunnels}
    found += [f"{name} is missing" for name in sorted(expected - set(services))]
    found += [f"{name} is not part of the demo" for name in sorted(set(services) - expected)]
    for name, service in sorted(services.items()):
        if service.get("ports"):
            found.append(f"{name} publishes a port")
        if "build" in service:
            found.append(f"{name} builds its image")
    return found


def _image_problems(services: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    tags: set[str] = set()
    for name in OWN:
        if name not in services:
            continue
        match = _OWN_IMAGE.fullmatch(str(services[name].get("image", "")))
        if match is None:
            found.append(f"{name} is not a registry image at a commit SHA")
        else:
            tags.add(match["tag"])
    if len(tags) > 1:
        found.append("the Skyhaul images are not all from one commit")
    for name in TUNNELS:
        image = str(services.get(name, {}).get("image", "@sha256:"))
        if "@sha256:" not in image:
            found.append(f"{name}'s image is not pinned by digest")
    return found


def _network_problems(config: Mapping[str, Any], services: Mapping[str, Any]) -> list[str]:
    """Membership by the Docker network each key resolves to, not by its Compose key: two keys
    with one ``name:`` are one network, and an external key can be any network on the host."""
    found: list[str] = []
    networks: Mapping[str, Any] = config.get("networks") or {}

    def resolved(key: str) -> str:
        return str((networks.get(key) or {}).get("name") or f"{PROJECT}_{key}")

    for key, network in sorted(networks.items()):
        if (network or {}).get("external"):
            found.append(f"the {key} network is external")
    for key in ("tunnel", "proxy"):
        if resolved(key) != f"{PROJECT}_{key}":
            found.append(f"the {key} network must be named {PROJECT}_{key}")
    members: dict[str, set[str]] = {}
    for name, service in sorted(services.items()):
        if "network_mode" in service:
            # host, or service:web, would share a network stack without joining any network.
            found.append(f"{name} sets network_mode")
        for key in service.get("networks") or {}:
            members.setdefault(resolved(str(key)), set()).add(name)
    tunnels = {name for name in TUNNELS if name in services}
    if members.get(f"{PROJECT}_tunnel", set()) != TUNNEL_MEMBERS | tunnels:
        found.append("the tunnel network must hold web and cloudflared only")
    if members.get(f"{PROJECT}_proxy", set()) != PROXY_MEMBERS:
        found.append("the proxy network must hold web, api and copilot only")
    web_networks = {resolved(str(key)) for key in services.get("web", {}).get("networks") or {}}
    if web_networks != {f"{PROJECT}_tunnel", f"{PROJECT}_proxy"}:
        found.append("web must be on the tunnel and proxy networks only")
    for key in ("proxy", "sandbox"):
        if not (networks.get(key) or {}).get("internal"):
            found.append(f"the {key} network must be internal")
    return found


def _setting_problems(services: Mapping[str, Any]) -> list[str]:
    api = _environment(services.get("api", {}))
    copilot = _environment(services.get("copilot", {}))
    found = [
        f"api needs {setting}"
        for setting, value in (
            ("AUTH_COOKIE_SECURE=true", api.get("AUTH_COOKIE_SECURE")),
            ("SANDBOX_ENABLED=true", api.get("SANDBOX_ENABLED")),
            ("TRUSTED_EDGE=cloudflare", api.get("TRUSTED_EDGE")),
        )
        if setting.split("=")[1] != str(value).lower()
    ]
    if not _at_most(api.get("SANDBOX_MAX_DRONES_TOTAL"), MAX_DRONES):
        found.append(f"api's SANDBOX_MAX_DRONES_TOTAL must be at most {MAX_DRONES}")
    if not _at_most(api.get("SANDBOX_DAILY_PER_IP"), SANDBOX_DAILY_MAX):
        found.append(f"api's SANDBOX_DAILY_PER_IP must be at most {SANDBOX_DAILY_MAX}")
    found += [f"api's {name} must be empty" for name in RAISED_LIMITS if api.get(name)]
    if str(copilot.get("TRUSTED_EDGE")) != "cloudflare":
        found.append("copilot needs TRUSTED_EDGE=cloudflare")
    if str(copilot.get("COPILOT_ALLOW_UNKNOWN_COUNTRY", "")).lower() == "true":
        found.append("copilot's COPILOT_ALLOW_UNKNOWN_COUNTRY must be off")
    if not str(copilot.get("COPILOT_MODEL_URL", "")).startswith(MODEL_URL):
        found.append("copilot's COPILOT_MODEL_URL must be Google's API")
    token = str(api.get("EDGE_TOKEN") or "")
    if not _TOKEN.fullmatch(token):
        found.append("api's EDGE_TOKEN must be at least 32 letters, digits, - or _")
    if str(copilot.get("EDGE_TOKEN") or "") != token:
        found.append("api and copilot must share one EDGE_TOKEN")
    if "cloudflared" in services and not _environment(services["cloudflared"]).get("TUNNEL_TOKEN"):
        found.append("cloudflared needs TUNNEL_TOKEN in .env")
    # The named tunnel serves skyhaul.dev, the Turnstile widget's host: visitors are checked
    # there (issue #314). A quick-tunnel rehearsal runs on another host, where a token can't pass.
    if "cloudflared" in services and not all(api.get(name) for name in TURNSTILE_KEYS):
        found.append("api needs TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY in .env")
    found += [
        f"{name} must not hold SIM_CONTROL_TOKEN"
        for name, service in sorted(services.items())
        if name not in CONTROL_TOKEN_HOLDERS and "SIM_CONTROL_TOKEN" in _environment(service)
    ]
    if not _mounts_edge_conf(services.get("web", {})):
        found.append(f"web must mount the edge snippet read-only at {EDGE_CONF_TARGET}")
    return found


def _environment(service: Mapping[str, Any]) -> Mapping[str, Any]:
    environment = service.get("environment") or {}
    return environment if isinstance(environment, Mapping) else {}


def _at_most(value: object, limit: int) -> bool:
    return str(value).isdigit() and 0 < int(str(value)) <= limit


def _mounts_edge_conf(web: Mapping[str, Any]) -> bool:
    return any(
        isinstance(volume, Mapping)
        and volume.get("target") == EDGE_CONF_TARGET
        and volume.get("read_only") is True
        for volume in web.get("volumes") or []
    )


def edge_snippet(token: str) -> str:
    """nginx's trusted-edge variables (deploy/web/nginx.conf) for the demo host."""
    if not _TOKEN.fullmatch(token):
        raise ProdStackError("EDGE_TOKEN must be at least 32 letters, digits, - or _")
    return (
        "# Written by tools/prod_stack.py edge-conf. Holds EDGE_TOKEN: never print or copy it.\n"
        "set $skyhaul_client_ip $http_cf_connecting_ip;\n"
        "set $skyhaul_country $http_cf_ipcountry;\n"
        f'set $skyhaul_edge "{token}";\n'
        "# Visitors reach Cloudflare over https only: the live updates' origin check needs it.\n"
        "set $skyhaul_proto https;\n"
    )


def env_value(env_file: Path, name: str) -> str:
    """One setting of an env file, without reading the others into anything that prints.

    A second line for it is refused: Compose would take the last and this the first, and nginx's
    token would then never match the services' (every visitor one unknown client)."""
    prefix = f"{name}="
    values = [
        line[len(prefix) :].strip()
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if line.startswith(prefix)
    ]
    if not values:
        raise ProdStackError(f"{name} is not in {env_file.name}")
    if len(values) > 1:
        raise ProdStackError(f"{name} is set more than once in {env_file.name}: keep one line")
    return values[0]


def write_edge_conf(out: Path, token: str, *, gid: int | None = NGINX_GID) -> None:
    """Replace ``out`` with the snippet, mode 640, group ``gid``: nginx reads it, others cannot.

    ``gid=None`` (``--owner-only``, the rehearsal on a Mac): mode 600, the user's own. Docker
    Desktop opens a bind mount's source as the Mac user and shows it to the container as owned by
    the container's user, so nginx reads it; macOS has no group 101 to give it to."""
    text = edge_snippet(token)
    out.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=out.parent, prefix=".edge-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        if gid is not None:
            os.chown(temporary, -1, gid)
        os.chmod(temporary, 0o600 if gid is None else 0o640)
        os.replace(temporary, out)
    except BaseException:
        # It holds the token: never leave it behind (without sudo, chown is refused).
        Path(temporary).unlink(missing_ok=True)
        raise


def main(argv: Sequence[str], stdin: Any = sys.stdin) -> int:
    if list(argv) == ["check"]:
        found = problems(json.load(stdin))
        for problem in found:
            print(f"prod_stack: {problem}", file=sys.stderr)
        if found:
            print("prod_stack: refusing to start the production stack", file=sys.stderr)
            return 1
        print("prod_stack: the production config passes every check")
        return 0
    if argv[:1] == ["edge-conf"] and len(argv) in (3, 4) and argv[3:] in ([], ["--owner-only"]):
        gid = None if argv[3:] else NGINX_GID
        try:
            write_edge_conf(Path(argv[2]), env_value(Path(argv[1]), "EDGE_TOKEN"), gid=gid)
        except ProdStackError as error:
            print(f"prod_stack: {error}", file=sys.stderr)
            return 1
        print(f"prod_stack: wrote the edge snippet to {argv[2]}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
