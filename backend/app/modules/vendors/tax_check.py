"""GSTIN / PAN checks for vendors (BR-002, D22, ADR-0009).

- At registration (self-service or added by a company) the offline checks must pass: a
  GSTIN with a wrong check digit, an unknown state code or an unknown PAN holder type is
  refused as a typing mistake.
- A check (offline checks + provider lookup) runs automatically when the vendor account
  is created, and again whenever the vendor or a company checking it asks.
- Outcome: ``verified`` only from a real provider that says the GSTIN is active and the
  registered name matches; ``problem`` when the number is wrong, or a real provider says
  cancelled / suspended / not found; otherwise ``not_verified``. A simulated result is
  never ``verified`` and never blocks a decision.
- Step 1 (mark checked) is refused while the latest real check shows a problem.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.tax_identity import GstinLookup, offline_check, provider

BLOCKING_STATUSES = ("cancelled", "suspended", "not_found")
_NAME_NOISE = re.compile(r"\b(private|pvt|limited|ltd|llp|the|and|co|company|m/s|ms)\b|[^a-z0-9 ]")

COLUMNS = (
    "id, gstin, pan, provider, simulated, checksum_ok, state_code, state_name,"
    " pan_matches_gstin, pan_holder_type, gstin_status, registered_name, trade_name,"
    " taxpayer_type, registration_date, name_matches, outcome, problems, note,"
    " requested_by_org, checked_at"
)


class InvalidTaxIdentity(ValueError):
    pass


def check_at_entry(gstin: str, pan: str | None) -> None:
    """Refuse typing mistakes before anything is stored."""
    result = offline_check(gstin, pan)
    if result.problems:
        raise InvalidTaxIdentity("; ".join(result.problems))


def _same_name(a: str | None, b: str | None) -> bool | None:
    if not a or not b:
        return None

    def norm(s: str) -> str:
        return " ".join(_NAME_NOISE.sub(" ", s.lower().replace("&", " and ")).split())

    return norm(a) == norm(b)


def _outcome(
    simulated: bool, problems: list[str], lookup: GstinLookup, name_ok: bool | None
) -> str:
    if problems:
        return "problem"
    if simulated:
        return "not_verified"
    if lookup.status in BLOCKING_STATUSES:
        return "problem"
    if lookup.status == "active" and name_ok:
        return "verified"
    return "not_verified"


def run_check(
    db: Session,
    *,
    vendor_org_id: uuid.UUID,
    requested_by_org: uuid.UUID,
    requested_by_user: uuid.UUID | None,
) -> dict[str, Any]:
    """Check the vendor's current GSTIN / PAN and store the result. A provider failure is
    stored as 'unavailable', never raised."""
    profile = db.execute(
        text("SELECT gstin, pan, display_name FROM vendor_profiles WHERE org_id = :o"),
        {"o": vendor_org_id},
    ).one()
    offline = offline_check(profile.gstin, profile.pan)
    source = provider()
    try:
        lookup = source.lookup_gstin(profile.gstin, claimed_name=profile.display_name)
    except Exception:
        lookup = GstinLookup("unavailable", note="The GST verification provider did not answer")
    problems = list(offline.problems)
    if not source.simulated and lookup.status in BLOCKING_STATUSES:
        problems.append(f"GST registration is {lookup.status.replace('_', ' ')}")
    name_ok = _same_name(lookup.registered_name, profile.display_name)
    if not source.simulated and name_ok is False:
        problems.append("registered name differs from the vendor's legal name")
    check_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO vendor_tax_checks (id, org_id, gstin, pan, provider, simulated,"
            " checksum_ok, state_code, state_name, pan_matches_gstin, pan_holder_type,"
            " gstin_status, registered_name, trade_name, taxpayer_type, registration_date,"
            " name_matches, outcome, problems, note, requested_by_org, requested_by_user)"
            " VALUES (:id, :o, :g, :p, :prov, :sim, :ck, :sc, :sn, :pm, :ph, :gs, :rn, :tn,"
            " :tt, :rd, :nm, :out, :probs, :note, :rbo, :rbu)"
        ),
        {
            "id": check_id,
            "o": vendor_org_id,
            "g": profile.gstin,
            "p": profile.pan,
            "prov": source.name,
            "sim": source.simulated,
            "ck": offline.checksum_ok,
            "sc": offline.state_code,
            "sn": offline.state_name,
            "pm": offline.pan_matches_gstin,
            "ph": offline.pan_holder_type,
            "gs": lookup.status,
            "rn": lookup.registered_name,
            "tn": lookup.trade_name,
            "tt": lookup.taxpayer_type,
            "rd": lookup.registration_date,
            "nm": name_ok,
            "out": _outcome(source.simulated, problems, lookup, name_ok),
            "probs": problems,
            "note": lookup.note[:300],
            "rbo": requested_by_org,
            "rbu": requested_by_user,
        },
    )
    latest_row = latest(db, vendor_org_id)
    assert latest_row is not None
    return latest_row


def latest(db: Session, vendor_org_id: uuid.UUID) -> dict[str, Any] | None:
    row = (
        db.execute(
            text(
                f"SELECT {COLUMNS} FROM vendor_tax_checks WHERE org_id = :o"  # noqa: S608
                " ORDER BY checked_at DESC, id LIMIT 1"
            ),
            {"o": vendor_org_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def history(db: Session, vendor_org_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {COLUMNS} FROM vendor_tax_checks WHERE org_id = :o"  # noqa: S608
            " ORDER BY checked_at DESC, id"
        ),
        {"o": vendor_org_id},
    ).mappings()
    return [dict(r) for r in rows]


def blocking_problem(db: Session, vendor_org_id: uuid.UUID) -> str | None:
    """Why step 1 may not pass the vendor, else None: an offline problem (always real), or
    a problem reported by a real provider in the latest check. Simulated lookups never
    block."""
    row = latest(db, vendor_org_id)
    if row is None:
        return None
    offline = list(offline_check(row["gstin"], row["pan"]).problems)
    if offline:
        return "; ".join(offline)
    if not row["simulated"] and row["outcome"] == "problem":
        return "; ".join(row["problems"]) or "the latest GST check found a problem"
    return None
