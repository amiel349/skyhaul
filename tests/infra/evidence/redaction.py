"""Keeping secrets out of evidence.

Two defences, used together:

- ``Secret`` wraps a value, so a traceback that prints a function's arguments, a dataclass
  repr or a stray f-string shows ``Secret(****)``. Only ``reveal()`` gives the value, at the
  point of use.
- ``Redactor`` scrubs finished text. It removes every registered value literally, and anything
  shaped like a credential (bearer tokens, JWTs, cookies, passwords in URLs and key/value
  pairs), so a value nobody registered is still caught.
"""

from __future__ import annotations

import json
import re
from typing import Final

PLACEHOLDER: Final = "[REDACTED]"
MIN_LITERAL_LENGTH: Final = 6
"""Shorter values are not removed literally: they would blank out ordinary words."""

_SENSITIVE_KEY = r"[\w-]*(?:password|passwd|secret|token|api_key)"

_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # JSON Web Tokens.
    (re.compile(r"\beyJ[\w-]{4,}\.[\w-]+\.[\w-]*"), PLACEHOLDER),
    (re.compile(r"(?i)\b(bearer\s+)[\w.~+/=-]{8,}"), rf"\g<1>{PLACEHOLDER}"),
    # Credential headers, as a header line or as an entry of a dict.
    (
        re.compile(
            r"(?i)((?:authorization|set-cookie|cookie|x-csrf-token)['\"]?\s*[:=]\s*)"
            r"(?:b?(['\"])[^'\"\r\n]*\2|[^\s'\"][^\r\n,}]*)"
        ),
        rf"\g<1>{PLACEHOLDER}",
    ),
    (re.compile(r"(skyhaul_(?:refresh|csrf)=)[^;\s'\",]+"), rf"\g<1>{PLACEHOLDER}"),
    # scheme://user:password@host
    (
        re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]*:)[^/\s@'\"]+(@)", re.IGNORECASE),
        rf"\g<1>{PLACEHOLDER}\g<2>",
    ),
    # "password": "...", token='...'
    (
        re.compile(rf"(?i)({_SENSITIVE_KEY}['\"]?\s*[:=]\s*)(['\"])(?:\\.|(?!\2)[^\\\r\n])+\2"),
        rf"\g<1>\g<2>{PLACEHOLDER}\g<2>",
    ),
    # password=... (connection strings, query strings)
    (
        re.compile(rf"(?i)({_SENSITIVE_KEY}=)(?![\s'\"\[])[^\s&;,)'\"]+"),
        rf"\g<1>{PLACEHOLDER}",
    ),
)


class Secret:
    """A value that never shows itself in a repr, a string or a traceback."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(****)"


class Redactor:
    def __init__(self) -> None:
        self._literals: set[str] = set()

    def register(self, *values: str | Secret) -> None:
        """Remove these values from all later output, in plain, JSON and repr spellings."""
        for value in values:
            plain = value.reveal() if isinstance(value, Secret) else value
            if len(plain) >= MIN_LITERAL_LENGTH:
                self._literals.update((plain, json.dumps(plain)[1:-1], repr(plain)[1:-1]))

    def secret(self, value: str) -> Secret:
        """A new secret, registered at birth (a token, a generated password)."""
        self.register(value)
        return Secret(value)

    def redact(self, text: str) -> str:
        # Longest first, so a value that contains another one is removed whole.
        for literal in sorted(self._literals, key=len, reverse=True):
            text = text.replace(literal, PLACEHOLDER)
        for pattern, replacement in _PATTERNS:
            text = pattern.sub(replacement, text)
        return text
