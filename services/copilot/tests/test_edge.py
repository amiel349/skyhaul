"""The visitor's country from the trusted edge, and who may use Gemini (ADR 0027)."""

from __future__ import annotations

import secrets

import pytest
from skyhaul_copilot.edge import (
    COUNTRY_HEADER,
    EDGE_HEADER,
    EXCLUDED,
    GEMINI_REGIONS,
    Edge,
    gemini_allowed,
)
from werkzeug.datastructures import Headers

TOKEN = secrets.token_urlsafe(32)


@pytest.mark.parametrize(
    ("country", "allowed"),
    [
        ("US", True),
        ("IL", True),
        ("JP", True),
        ("DE", False),  # EEA
        ("NO", False),  # EEA, outside the EU
        ("GB", False),
        ("CH", False),
        ("AX", False),  # EU outermost regions, on Google's list under their own codes
        ("GF", False),
        ("RE", False),
        ("CN", False),  # not on Google's list
        ("RU", False),
        ("XX", False),  # Cloudflare: unknown
        ("T1", False),  # Cloudflare: Tor
    ],
)
def test_gemini_is_for_googles_regions_outside_the_eea_uk_and_switzerland(
    country: str, allowed: bool
) -> None:
    assert gemini_allowed(country) is allowed


def test_the_lists_are_complete_as_copied() -> None:
    assert (len(GEMINI_REGIONS), len(EXCLUDED)) == (231, 39)


def test_without_an_edge_every_country_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRUSTED_EDGE", raising=False)
    edge = Edge.from_env()

    assert edge.country(Headers({COUNTRY_HEADER: "US", EDGE_HEADER: TOKEN})) is None


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({COUNTRY_HEADER: "US", EDGE_HEADER: TOKEN}, "US"),
        ({COUNTRY_HEADER: "US"}, None),  # no secret: not from nginx
        ({COUNTRY_HEADER: "US", EDGE_HEADER: "wrong"}, None),
        ({COUNTRY_HEADER: "us", EDGE_HEADER: TOKEN}, None),
        ({COUNTRY_HEADER: "", EDGE_HEADER: TOKEN}, None),
        ({COUNTRY_HEADER: "USA", EDGE_HEADER: TOKEN}, None),
    ],
)
def test_behind_the_edge_the_country_counts_only_with_nginxs_secret(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], expected: str | None
) -> None:
    monkeypatch.setenv("TRUSTED_EDGE", "cloudflare")
    monkeypatch.setenv("EDGE_TOKEN", TOKEN)
    monkeypatch.delenv("COPILOT_ALLOW_UNKNOWN_COUNTRY", raising=False)

    assert Edge.from_env().country(Headers(headers)) == expected


@pytest.mark.parametrize(
    ("edge", "token", "allow_unknown"),
    [
        ("cloudflare", "", ""),
        ("cloudflare", "short", ""),
        ("x", TOKEN, ""),
        ("cloudflare", TOKEN, "true"),  # behind the edge, unknown must never mean Gemini
    ],
)
def test_a_bad_edge_setting_stops_the_start(
    monkeypatch: pytest.MonkeyPatch, edge: str, token: str, allow_unknown: str
) -> None:
    monkeypatch.setenv("TRUSTED_EDGE", edge)
    monkeypatch.setenv("EDGE_TOKEN", token)
    monkeypatch.setenv("COPILOT_ALLOW_UNKNOWN_COUNTRY", allow_unknown)

    with pytest.raises(ValueError, match=r"TRUSTED_EDGE|EDGE_TOKEN|ALLOW_UNKNOWN"):
        Edge.from_env()
    assert TOKEN not in repr(Edge(TOKEN))
