"""GSTIN and PAN checks (BR-002, D22, ADR-0009).

Two parts:
1. **Offline checks** that need no provider and are always real: GSTIN format and its
   check digit (catches typing mistakes), the state code, the PAN inside the GSTIN, and
   the PAN holder type (4th character).
2. **A lookup port** for a GST data provider (GSP / API) that confirms the registration is
   active and returns the registered name. Adapters:
   - ``simulated`` — development and demos only; every result is marked simulated and can
     never make a vendor "verified". Refused in production (config guard).
   - ``none`` — no provider: nothing is looked up; the company checks the documents by
     hand (D22 default). Allowed in production.
   A real provider adapter is added when one is chosen (D22).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Protocol

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_FORMAT = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN_FORMAT = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")

STATES = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan",
    "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh",
    "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha",
    "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "25": "Daman & Diu", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra",
    "28": "Andhra Pradesh (before 2014)", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep",
    "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman & Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh",
    "38": "Ladakh", "97": "Other Territory", "99": "Centre Jurisdiction",
}  # fmt: skip
PAN_HOLDERS = {
    "P": "Individual", "C": "Company", "H": "Hindu Undivided Family", "F": "Firm / LLP",
    "A": "Association of Persons", "T": "Trust", "B": "Body of Individuals",
    "L": "Local Authority", "J": "Artificial Juridical Person", "G": "Government",
}  # fmt: skip


def gstin_check_digit(first14: str) -> str:
    """The 15th character of a GSTIN, computed from the first 14 (mod-36 Luhn variant)."""
    total = 0
    for i, ch in enumerate(first14):
        product = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


@dataclass(frozen=True)
class OfflineCheck:
    format_ok: bool
    checksum_ok: bool
    state_code: str | None
    state_name: str | None
    pan_matches_gstin: bool | None
    pan_holder_type: str | None
    problems: tuple[str, ...]


def offline_check(gstin: str, pan: str | None) -> OfflineCheck:
    g = gstin.strip().upper()
    p = pan.strip().upper() if pan else None
    problems: list[str] = []
    format_ok = bool(GSTIN_FORMAT.match(g))
    if not format_ok:
        problems.append("GSTIN format is invalid")
    checksum_ok = format_ok and gstin_check_digit(g[:14]) == g[14]
    if format_ok and not checksum_ok:
        problems.append("GSTIN check digit does not match; please re-check the number")
    state_code = g[:2] if format_ok else None
    state_name = STATES.get(state_code) if state_code else None
    if format_ok and state_name is None:
        problems.append(f"GSTIN state code {state_code} does not exist")
    holder = PAN_HOLDERS.get(g[5]) if format_ok else None
    if format_ok and holder is None:
        problems.append("the PAN inside the GSTIN has an unknown holder type")
    pan_match: bool | None = None
    if p is not None:
        if not PAN_FORMAT.match(p):
            problems.append("PAN format is invalid")
        pan_match = format_ok and g[2:12] == p
        if format_ok and not pan_match:
            problems.append("PAN does not match the PAN inside the GSTIN")
    return OfflineCheck(
        format_ok, checksum_ok, state_code, state_name, pan_match, holder, tuple(problems)
    )


# -- lookup port ------------------------------------------------------------------------

GSTIN_STATUSES = ("active", "cancelled", "suspended", "not_found", "not_checked", "unavailable")


@dataclass(frozen=True)
class GstinLookup:
    status: str  # one of GSTIN_STATUSES
    registered_name: str | None = None
    trade_name: str | None = None
    taxpayer_type: str | None = None
    registration_date: date | None = None
    note: str = ""


class TaxIdentityProvider(Protocol):
    name: str
    simulated: bool

    def lookup_gstin(self, gstin: str, *, claimed_name: str) -> GstinLookup: ...


class NoProvider:
    """No provider configured: nothing is looked up (D22: manual review)."""

    name = "none"
    simulated = False

    def lookup_gstin(self, gstin: str, *, claimed_name: str) -> GstinLookup:
        return GstinLookup(
            "not_checked",
            note="No GST verification provider is configured; check the GST certificate by hand.",
        )


class SimulatedProvider:
    """Development and demos only. Results look realistic but are marked simulated and can
    never make a vendor "verified". Deterministic: a GSTIN whose 13th character (entity
    number) is 9 comes back cancelled; one whose 13th character is 8 is not found."""

    name = "simulated"
    simulated = True

    def lookup_gstin(self, gstin: str, *, claimed_name: str) -> GstinLookup:
        if gstin[12] == "9":
            return GstinLookup("cancelled", claimed_name, note="Simulated result")
        if gstin[12] == "8":
            return GstinLookup("not_found", note="Simulated result")
        return GstinLookup(
            "active",
            registered_name=claimed_name,
            taxpayer_type="Regular",
            note="Simulated result: not verified",
        )


class ProviderError(RuntimeError):
    pass


def build_provider(name: str) -> TaxIdentityProvider:
    if name == "simulated":
        return SimulatedProvider()
    if name == "none":
        return NoProvider()
    raise ProviderError(f"unknown GST verification provider {name!r}")


_override: TaxIdentityProvider | None = None


def set_provider(provider: TaxIdentityProvider | None) -> None:
    """Replace the configured provider (tests); None restores it."""
    global _override
    _override = provider


@lru_cache
def _configured() -> TaxIdentityProvider:
    from app.core.config import get_settings

    return build_provider(get_settings().tax_identity_provider)


def provider() -> TaxIdentityProvider:
    return _override or _configured()
