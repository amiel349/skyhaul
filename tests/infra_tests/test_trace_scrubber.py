"""No secret survives in a Playwright trace, and a trace that cannot be proven clean is not
kept. The traces here are built like real ones, with canary secrets in every place a real one
holds credentials. Canaries are assembled at runtime (see test_redaction.py)."""

from __future__ import annotations

import base64
import json
import zipfile
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import pytest

from tests.client.redaction import PLACEHOLDER, Redactor
from tests.infra.artifacts.leak_check import LeakCheck, UnsafeArtifact
from tests.infra.artifacts.trace_scrubber import TraceScrubber

JPEG = b"\xff\xd8\xff\xe0" + bytes(range(256))
WOFF2 = b"wOF2" + bytes(range(255, 0, -1))


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Qm47xR2pZ"])


# Registered, as the framework knows them: a generated password and the admin's token.
PASSWORD = _canary("Password") + "+/ &="
KNOWN_TOKEN = _canary("KnownToken")
# Never registered: only their place in the trace tells what they are.
ACCESS = _canary("Access")
REFRESH = _canary("Refresh")
OLD_REFRESH = _canary("OldRefresh")
CSRF = _canary("Csrf")
SOCKET = _canary("Socket")
CONTROL = _canary("Control")
JWT = ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJjYW5hcnkifQ", _canary("Signature")])
EVERY_SECRET = (
    PASSWORD,
    KNOWN_TOKEN,
    ACCESS,
    REFRESH,
    OLD_REFRESH,
    CSRF,
    SOCKET,
    CONTROL,
    JWT,
)


def _spelled(secret: str) -> list[bytes]:
    """The ways this test looks for a secret, written independently of the redactor."""
    raw = secret.encode()
    return [
        raw,
        json.dumps(secret)[1:-1].encode(),
        quote_plus(secret).encode(),
        base64.b64encode(raw).rstrip(b"="),
    ]


def _network_entry() -> dict[str, Any]:
    return {
        "type": "resource-snapshot",
        "snapshot": {
            "request": {
                "method": "POST",
                "url": "http://127.0.0.1:28080/api/v1/auth/refresh",
                "headers": [
                    {"name": "Authorization", "value": f"Bearer {ACCESS}"},
                    {"name": "cookie", "value": f"skyhaul_refresh={REFRESH}; theme={CONTROL}"},
                    {"name": "X-CSRF-Token", "value": CSRF},
                    {"name": "accept", "value": "application/json"},
                ],
                "cookies": [{"name": "skyhaul_refresh", "value": REFRESH}],
                "postData": {
                    "mimeType": "application/x-www-form-urlencoded",
                    "text": f"email=a%40example.com&password={quote_plus(PASSWORD)}",
                },
            },
            "response": {
                "status": HTTPStatus.OK,
                "headers": [
                    {
                        "name": "set-cookie",
                        "value": f"skyhaul_refresh={OLD_REFRESH}; HttpOnly; Path=/api/v1/auth",
                    },
                    {"name": "set-cookie", "value": f"skyhaul_csrf={CSRF}; Path=/"},
                ],
                "cookies": [{"name": "skyhaul_csrf", "value": CSRF}],
            },
        },
    }


def _members() -> dict[str, bytes]:
    snapshot = {
        "type": "frame-snapshot",
        # A DOM snapshot keeps what an input holds; a log line keeps request headers.
        "snapshot": {"html": ["INPUT", {"__playwright_value_": PASSWORD}]},
    }
    log = {"type": "log", "message": f"  - cookie: skyhaul_refresh={REFRESH}"}
    console = {"type": "console", "text": f"token {KNOWN_TOKEN} then {JWT} and again {ACCESS}"}
    call = {
        "type": "before",
        "params": {
            "postData": base64.b64encode(f'{{"password": "{PASSWORD}"}}'.encode()).decode(),
            "headers": [{"name": "authorization", "value": f"Bearer {KNOWN_TOKEN}"}],
        },
    }
    frame = {"type": "send", "opcode": 1, "data": f'40/fleet,{{"token":"{SOCKET}"}}'}
    body = {"access_token": ACCESS, "csrf_token": CSRF, "expires_in": 900}
    lines = [snapshot, log, console, call]
    return {
        "trace.trace": ("\n".join(json.dumps(line) for line in lines) + "\n").encode(),
        "trace.network": (json.dumps(_network_entry()) + "\n").encode(),
        "trace.stacks": json.dumps({"files": ["tests/e2e/ui/test_x.py"], "stacks": []}).encode(),
        "resources/1a.json": json.dumps(body).encode(),
        "resources/2b.jsonl": (json.dumps(frame) + "\n").encode(),
        # A page that echoes a secret as text.
        "resources/3c.html": f"<p>{KNOWN_TOKEN}</p><!-- {JWT} {REFRESH} -->".encode(),
        "resources/4d.woff2": WOFF2,
        "screencast/page@1.jpeg": JPEG,
    }


def _zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def _read(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.fixture
def redactor() -> Redactor:
    redactor = Redactor()
    redactor.register(PASSWORD, KNOWN_TOKEN)
    return redactor


@pytest.fixture
def scrubber(redactor: Redactor) -> TraceScrubber:
    return TraceScrubber(redactor, LeakCheck(redactor))


def test_no_secret_survives_in_any_decompressed_member(
    tmp_path: Path, scrubber: TraceScrubber
) -> None:
    raw = _zip(tmp_path / "raw.zip", _members())

    scrubber.scrub(raw, tmp_path / "clean.zip")

    cleaned = _read(tmp_path / "clean.zip")
    assert cleaned.keys() == _members().keys()
    leaks = [
        (name, secret)
        for name, data in cleaned.items()
        for secret in EVERY_SECRET
        if any(spelling in data for spelling in _spelled(secret))
    ]
    assert leaks == []


def test_the_scrubbed_trace_is_still_a_trace(tmp_path: Path, scrubber: TraceScrubber) -> None:
    scrubber.scrub(_zip(tmp_path / "raw.zip", _members()), tmp_path / "clean.zip")

    cleaned = _read(tmp_path / "clean.zip")
    for name in ("trace.trace", "trace.network", "resources/2b.jsonl"):
        assert [json.loads(line) for line in cleaned[name].decode().splitlines()]
    snapshot = json.loads(cleaned["trace.network"])["snapshot"]
    headers = {h["name"]: h["value"] for h in snapshot["request"]["headers"]}
    assert headers == {
        "Authorization": PLACEHOLDER,
        "cookie": PLACEHOLDER,
        "X-CSRF-Token": PLACEHOLDER,
        "accept": "application/json",
    }
    assert snapshot["request"]["method"] == "POST"
    assert json.loads(cleaned["resources/1a.json"])["expires_in"] == 900
    # Pictures and fonts are not rewritten.
    assert (cleaned["screencast/page@1.jpeg"], cleaned["resources/4d.woff2"]) == (JPEG, WOFF2)


@pytest.mark.parametrize(
    ("member", "content", "reason"),
    [
        ("resources/blob.bin", b"\x00\x93\xff unknown", "binary of an unknown kind"),
        ("resources/inner.zip", b"PK\x03\x04\x14\x00\x00\x00\x08\x00\x9f\xff", "unknown kind"),
        ("resources/nul.txt", b"text\x00text", "binary of an unknown kind"),
        ("resources/photo.jpeg", JPEG + PASSWORD.encode(), "a registered secret"),
        ("resources/shot.jpeg", JPEG + JWT.encode(), "a JSON Web Token"),
    ],
    ids=["unknown-binary", "nested-zip", "nul-bytes", "secret-in-a-picture", "jwt-in-a-picture"],
)
def test_a_trace_that_cannot_be_proven_clean_is_withheld(
    tmp_path: Path, scrubber: TraceScrubber, member: str, content: bytes, reason: str
) -> None:
    raw = _zip(tmp_path / "raw.zip", _members() | {member: content})

    with pytest.raises(UnsafeArtifact, match=reason) as raised:
        scrubber.scrub(raw, tmp_path / "clean.zip")

    assert not (tmp_path / "clean.zip").exists()
    assert PASSWORD not in str(raised.value)


def test_the_final_check_catches_what_the_rewrite_missed(
    tmp_path: Path, scrubber: TraceScrubber, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scrubber, "_scrubbed", lambda text: text)  # a broken scrubber

    with pytest.raises(UnsafeArtifact, match="still holds"):
        scrubber.scrub(_zip(tmp_path / "raw.zip", _members()), tmp_path / "clean.zip")

    assert not (tmp_path / "clean.zip").exists()


def test_a_damaged_trace_is_withheld(tmp_path: Path, scrubber: TraceScrubber) -> None:
    raw = tmp_path / "raw.zip"
    raw.write_bytes(b"not a zip")

    with pytest.raises(UnsafeArtifact, match="could not be scrubbed: BadZipFile"):
        scrubber.scrub(raw, tmp_path / "clean.zip")


@pytest.mark.parametrize(
    ("content", "found"),
    [
        (f"x {KNOWN_TOKEN} y", "a registered secret"),
        (f"password={quote_plus(PASSWORD)}", "a registered secret"),
        (base64.b64encode(f"user:{KNOWN_TOKEN}!".encode()).decode(), "a registered secret"),
        (base64.b64encode(f"id {JWT}".encode()).decode(), "a JSON Web Token, base64 encoded"),
        (f"sent {JWT}", "a JSON Web Token"),
        ("Authorization: Bearer " + _canary("Unregistered"), "a bearer token"),
        ("skyhaul_csrf=" + _canary("Unregistered"), "a session cookie"),
        (json.dumps({"name": "Cookie", "value": "a=b"}), "an unredacted 'cookie' field"),
        (json.dumps({"deep": [{"csrf_token": "abc"}]}), "an unredacted 'csrf_token' field"),
    ],
    ids=[
        "literal",
        "url-encoded",
        "inside-base64",
        "base64-jwt",
        "jwt",
        "bearer",
        "cookie",
        "header-field",
        "key-field",
    ],
)
def test_the_check_recognises_a_leak(redactor: Redactor, content: str, found: str) -> None:
    problem = LeakCheck(redactor).problem_in(content.encode())

    assert problem is not None
    assert found in problem or "a registered secret" in problem
    assert KNOWN_TOKEN not in problem


def test_the_check_accepts_redacted_artifacts(redactor: Redactor) -> None:
    line = json.dumps(
        {
            "headers": [{"name": "cookie", "value": PLACEHOLDER}],
            "access_token": PLACEHOLDER,
            "sha1": "3f786850e387550fdab836ed7e6dc881de23001b",
            "note": f"skyhaul_csrf={PLACEHOLDER}; a bearer token is required",
        }
    )

    assert LeakCheck(redactor).problem_in(line.encode()) is None
