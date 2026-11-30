"""The last gate before an artifact is kept: look for secrets in the finished bytes.

It is deliberately separate from the code that removes them, so a gap in a scrubber is found
here instead of in an uploaded file. It reports what kind of thing it found, never the value.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

from tests.infra.artifacts.redaction import PLACEHOLDER, Redactor

SENSITIVE_HEADERS: Final = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-csrf-token"}
)
SENSITIVE_COOKIES: Final = frozenset({"skyhaul_refresh", "skyhaul_csrf"})
SENSITIVE_KEYS: Final = frozenset(
    {"password", "token", "access_token", "refresh_token", "csrf_token", "authorization"}
)

_JWT: Final = re.compile(rb"\beyJ[\w-]{4,}\.eyJ[\w-]+\.[\w-]+")
_SHAPES: Final[tuple[tuple[re.Pattern[bytes], str], ...]] = (
    (_JWT, "a JSON Web Token"),
    (re.compile(rb"(?i)\bbearer\s+[\w.~+/=-]{16,}"), "a bearer token"),
    (re.compile(rb"skyhaul_(?:refresh|csrf)=[\w~+/=%.-]{8,}"), "a session cookie"),
)
_BASE64: Final = re.compile(rb"[A-Za-z0-9+/_-]{24,}={0,2}")


class UnsafeArtifact(Exception):
    """The artifact could not be proven free of secrets, so it must not be kept."""


def json_documents(text: str) -> list[Any] | None:
    """The values of a JSON document or of JSON lines; None for any other text."""
    try:
        return [json.loads(text)]
    except ValueError:
        pass
    try:
        return [json.loads(line) for line in text.split("\n") if line.strip()]
    except ValueError:
        return None


class LeakCheck:
    def __init__(self, redactor: Redactor) -> None:
        self._redactor = redactor

    def problem_in(self, data: bytes) -> str | None:
        """What gives the bytes away, or None. Looks at the bytes as they are, inside their
        base64 runs and, for JSON, at every field that holds a credential."""
        if found := self._in_bytes(data):
            return found
        for run in _BASE64.findall(data):
            if (decoded := _decoded(run)) and (found := self._in_bytes(decoded)):
                return f"{found}, base64 encoded"
        try:
            text = data.decode()
        except UnicodeDecodeError:
            return None
        for document in json_documents(text) or ():
            if field := next(_exposed_fields(document), None):
                return f"an unredacted {field!r} field"
        return None

    def require_clean(self, data: bytes, name: str) -> None:
        if problem := self.problem_in(data):
            raise UnsafeArtifact(f"{name} still holds {problem}")

    def require_clean_zip(self, path: Path) -> None:
        """Every member, decompressed."""
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                self.require_clean(archive.read(info), info.filename)
                self.require_clean(info.filename.encode(), "a member name")

    def _in_bytes(self, data: bytes) -> str | None:
        if any(literal.encode() in data for literal in self._redactor.literals):
            return "a registered secret"
        return next((what for shape, what in _SHAPES if shape.search(data)), None)


def _decoded(run: bytes) -> bytes | None:
    body = run.rstrip(b"=").replace(b"-", b"+").replace(b"_", b"/")
    try:
        return base64.b64decode(body + b"=" * (-len(body) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None


def _exposed_fields(value: Any) -> Iterator[str]:
    """Names of credential headers, cookies and keys whose value is still there."""
    if isinstance(value, dict):
        name = value.get("name")
        if (
            isinstance(name, str)
            and name.lower() in SENSITIVE_HEADERS | SENSITIVE_COOKIES
            and _is_exposed(value.get("value"))
        ):
            yield name.lower()
        for key, item in value.items():
            if key.lower() in SENSITIVE_KEYS | SENSITIVE_HEADERS and _is_exposed(item):
                yield key.lower()
            yield from _exposed_fields(item)
    elif isinstance(value, list):
        for item in value:
            yield from _exposed_fields(item)


def _is_exposed(value: object) -> bool:
    return isinstance(value, str) and value not in ("", PLACEHOLDER)
