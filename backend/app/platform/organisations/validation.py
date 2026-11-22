"""Indian business identifier formats. Format checks only: they never mark anything
as verified (decision D22)."""

from __future__ import annotations

import re

GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
CIN = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")


class InvalidIdentifier(ValueError):
    pass


def normalise_ids(
    gstin: str | None, pan: str | None, cin: str | None
) -> tuple[str | None, str | None, str | None]:
    g = gstin.strip().upper() if gstin else None
    p = pan.strip().upper() if pan else None
    c = cin.strip().upper() if cin else None
    if g and not GSTIN.match(g):
        raise InvalidIdentifier("GSTIN format is invalid")
    if p and not PAN.match(p):
        raise InvalidIdentifier("PAN format is invalid")
    if c and not CIN.match(c):
        raise InvalidIdentifier("CIN format is invalid")
    # A GSTIN embeds the holder's PAN in characters 3-12.
    if g and p and g[2:12] != p:
        raise InvalidIdentifier("PAN does not match the PAN inside the GSTIN")
    return g, p, c


def suggest_company_size(employees: int) -> str:
    """Reference wizard bands: 'up to ~50', '~50-500', '500+' (screenshot 02a).

    The reference bands are approximate; this is a suggestion the registrant can change.
    """
    if employees <= 50:
        return "small"
    if employees <= 500:
        return "medium"
    return "large"
