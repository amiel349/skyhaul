"""The visitor's country, from the public demo's trusted edge (ADR 0027).

Cloudflare sets ``CF-IPCountry`` on every request; nginx forwards it as ``X-Skyhaul-Country``
with its secret in ``X-Skyhaul-Edge``. Without ``TRUSTED_EDGE=cloudflare``, or without the
right secret, the country is unknown: any client can send a country header, and any container
on the internal network can reach the copilot.
"""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, field

from werkzeug.datastructures import Headers

EDGE_HEADER = "X-Skyhaul-Edge"
COUNTRY_HEADER = "X-Skyhaul-Country"
_CODE = re.compile(r"[A-Z]{2}")


# Google's available regions for the Gemini API, copied on 2026-12-13 from
# https://aistudio.google.com/docs/available-regions (231 entries; Kosovo as XK, the code
# Cloudflare uses). Copy the page again when Google changes it.
_REGIONS = """
    AD AE AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR
    BS BT BW BZ CA CC CD CF CG CH CI CK CL CM CO CR CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG
    EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GQ GR GS GT GU GW GY HM HN
    HR HT HU ID IE IL IM IN IO IQ IS IT JE JM JO JP KE KG KH KI KM KN KR KW KY KZ LA LB LC LI
    LK LR LS LT LU LV LY MA MC MD ME MG MH MK ML MN MP MR MS MT MU MV MW MX MY MZ NA NC NE NF
    NG NI NL NO NP NR NU NZ OM PA PE PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RW SA SB SC
    SD SE SG SH SI SK SL SM SN SO SR SS ST SV SY SZ TC TD TG TH TJ TK TL TM TN TO TR TT TV TW
    TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS XK YE ZA ZM ZW
"""
GEMINI_REGIONS = frozenset(_REGIONS.split())

# The free tier may not serve users in the EEA, the UK or Switzerland (product note M5). The EEA
# includes the EU's outermost regions, which have codes of their own that Cloudflare reports:
# Aland (AX), French Guiana (GF), Guadeloupe (GP), Martinique (MQ), Reunion (RE), Mayotte (YT),
# Saint Martin (MF). Overseas countries and territories (PM, BL, NC, ...) are not EU.
_EXCLUDED = """
AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE IS LI NO
GB CH
AX GF GP MQ RE YT MF
"""
EXCLUDED = frozenset(_EXCLUDED.split())


def gemini_allowed(country: str) -> bool:
    """A known country where the copilot may call Gemini. ``XX`` (unknown) and ``T1`` (Tor)
    are not on Google's list, so they are refused like any other."""
    return country in GEMINI_REGIONS and country not in EXCLUDED


@dataclass(frozen=True)
class Edge:
    token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> Edge:
        edge = os.getenv("TRUSTED_EDGE", "").strip().lower()
        if not edge:
            return cls()
        if edge != "cloudflare":
            raise ValueError("TRUSTED_EDGE must be empty or cloudflare")
        token = os.getenv("EDGE_TOKEN", "")
        if len(token) < 32:
            raise ValueError("EDGE_TOKEN must be at least 32 characters with TRUSTED_EDGE set")
        # Behind the edge an unknown country is a request nginx did not vouch for: it must never
        # be given Gemini, so the dev and E2E switch that allows it cannot be on here.
        if os.getenv("COPILOT_ALLOW_UNKNOWN_COUNTRY", "").strip().lower() == "true":
            raise ValueError("COPILOT_ALLOW_UNKNOWN_COUNTRY must be off with TRUSTED_EDGE set")
        return cls(token)

    def country(self, headers: Headers) -> str | None:
        """The two-letter country nginx vouches for, or None when it is unknown."""
        if self.token is None:
            return None
        if not hmac.compare_digest(headers.get(EDGE_HEADER, "").encode(), self.token.encode()):
            return None
        code = headers.get(COUNTRY_HEADER, "").strip()
        return code if _CODE.fullmatch(code) else None
