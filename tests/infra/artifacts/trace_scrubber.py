"""Making a Playwright trace safe to keep.

A trace is a zip. Its network log, WebSocket frames, response bodies, DOM snapshots and
action log hold the access token, the session cookies, the CSRF token and whatever was typed.
Every member is decompressed and rewritten:

1. Harvest: every credential found in a known place (a header, a cookie, a token field) is
   registered with the redactor, so its other copies are found too, wherever they are.
2. Redact: JSON is rewritten value by value (the file stays valid for the trace viewer),
   other text as a whole.
3. Verify: ``LeakCheck`` reads the finished zip. If it finds anything, or if a member is of a
   kind that cannot be inspected, the artifact is withheld. It fails closed.

Images and fonts are kept as they are, after a search of their bytes. A picture can only show
what the page showed; where a password was typed, no trace is kept at all
(``browser_artifacts.py``).
"""

from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

from tests.infra.artifacts.leak_check import (
    SENSITIVE_COOKIES,
    SENSITIVE_HEADERS,
    SENSITIVE_KEYS,
    LeakCheck,
    UnsafeArtifact,
    json_documents,
)
from tests.infra.artifacts.redaction import PLACEHOLDER, Redactor

_BINARY_KINDS: Final = (
    b"\xff\xd8\xff",  # JPEG: the screencast frames
    b"\x89PNG\r\n\x1a\n",
    b"GIF8",
    b"wOFF",
    b"wOF2",
)
_COOKIE_HEADERS: Final = frozenset({"cookie", "set-cookie"})
_COOKIE_ATTRIBUTES: Final = frozenset(
    {"path", "domain", "expires", "max-age", "samesite", "secure", "httponly", "priority"}
)
# Credentials inside a longer string: a Socket.IO frame, a request body, a log line.
_EMBEDDED: Final = (
    re.compile(
        r'"(?:password|token|access_token|refresh_token|csrf_token)"\s*:\s*"((?:\\.|[^"\\])+)"'
    ),
    re.compile(r"skyhaul_(?:refresh|csrf)=([^;\s'\",]+)"),
    re.compile(r"(?i)\bbearer\s+([\w.~+/=-]{16,})"),
)
_BASE64_VALUE: Final = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")


class TraceScrubber:
    def __init__(self, redactor: Redactor, leak_check: LeakCheck) -> None:
        self._redactor = redactor
        self._leak_check = leak_check

    def scrub(self, raw: Path, clean: Path) -> None:
        """Write the safe copy of ``raw`` to ``clean``. Raises ``UnsafeArtifact`` and leaves
        no ``clean`` file when safety cannot be shown."""
        try:
            self._rewrite(raw, clean)
            self._leak_check.require_clean_zip(clean)
        except UnsafeArtifact:
            clean.unlink(missing_ok=True)
            raise
        except Exception as exc:
            # A damaged zip or a shape this code does not expect: withheld, not guessed at.
            clean.unlink(missing_ok=True)
            raise UnsafeArtifact(f"the trace could not be scrubbed: {type(exc).__name__}") from None

    def _rewrite(self, raw: Path, clean: Path) -> None:
        with zipfile.ZipFile(raw) as source:
            names = source.namelist()
            if len(set(names)) != len(names):
                raise UnsafeArtifact("the trace has two members of one name")
            members = {name: source.read(name) for name in names}
        texts: dict[str, str] = {}
        for name, data in members.items():
            if data.startswith(_BINARY_KINDS):
                continue
            try:
                texts[name] = data.decode()
            except UnicodeDecodeError:
                raise UnsafeArtifact(f"{name} is binary of an unknown kind") from None
            if "\0" in texts[name]:
                raise UnsafeArtifact(f"{name} is binary of an unknown kind")
        # All of them first: a token seen only in one file may be copied in another.
        for text in texts.values():
            self._harvest(text)
        with zipfile.ZipFile(clean, "w", compression=zipfile.ZIP_DEFLATED) as target:
            for name, data in members.items():
                target.writestr(name, self._scrubbed(texts[name]) if name in texts else data)

    def _harvest(self, text: str) -> None:
        documents = json_documents(text)
        found = _credentials_in(documents if documents is not None else text)
        self._redactor.register(*(value for value in found if value != PLACEHOLDER))

    def _scrubbed(self, text: str) -> str:
        documents = json_documents(text)
        if documents is None:
            return self._redactor.redact(text)
        return "\n".join(
            json.dumps(self._scrubbed_value(document), separators=(",", ":"))
            for document in documents
        ) + ("\n" if text.endswith("\n") else "")

    def _scrubbed_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._scrubbed_string(value)
        if isinstance(value, list):
            return [self._scrubbed_value(item) for item in value]
        if not isinstance(value, dict):
            return value
        name = value.get("name")
        sensitive_pair = isinstance(name, str) and name.lower() in (
            SENSITIVE_HEADERS | SENSITIVE_COOKIES
        )
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            held = key.lower() in SENSITIVE_KEYS | SENSITIVE_HEADERS or (
                sensitive_pair and key == "value"
            )
            if held and isinstance(item, str) and item:
                cleaned[key] = PLACEHOLDER
            else:
                cleaned[self._redactor.redact(key)] = self._scrubbed_value(item)
        return cleaned

    def _scrubbed_string(self, text: str) -> str:
        if _BASE64_VALUE.fullmatch(text) and self._leak_check.problem_in(text.encode()):
            return PLACEHOLDER
        return self._redactor.redact(text)


def _credentials_in(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        for pattern in _EMBEDDED:
            yield from pattern.findall(value)
    elif isinstance(value, list):
        for item in value:
            yield from _credentials_in(item)
    elif isinstance(value, dict):
        name, held = value.get("name"), value.get("value")
        if isinstance(name, str) and isinstance(held, str):
            yield from _header_credentials(name.lower(), held)
        for key, item in value.items():
            if isinstance(item, str):
                yield from _header_credentials(key.lower(), item)
                if key.lower() in SENSITIVE_KEYS:
                    yield item
            yield from _credentials_in(item)


def _header_credentials(name: str, value: str) -> Iterator[str]:
    """The secret parts of a header's or cookie's value."""
    if name in _COOKIE_HEADERS:
        # "a=1; b=2", or one Set-Cookie per line with its attributes.
        for part in re.split(r"[;\n]", value):
            cookie, separator, held = part.strip().partition("=")
            if separator and cookie.lower() not in _COOKIE_ATTRIBUTES:
                yield held
    elif name in ("authorization", "proxy-authorization"):
        yield value.rpartition(" ")[2]
    elif name == "x-csrf-token" or name in SENSITIVE_COOKIES:
        yield value
