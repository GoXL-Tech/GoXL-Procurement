"""GST Verification part 2: vendor GST compliance and the vendors' filing proofs.

Sources (see migration pay_0007): screen-specifications.md §20 ("Vendor GST compliance" tab;
actions "Ask vendor to file or pay GST" and "Verify the proof a vendor uploads"), the
reference prototype (the compliance tab shows the last three return months per vendor with
GSTR-1 and GSTR-3B and the ARN uploaded; the vendor's GST tab lets it upload the ARN /
challan for a month; "Verify proof" marks the vendor compliant for that month), BR-504 and
BR-505.

Without a GST data provider (GSP) the GSTR-1 status of a month is read from the company's
own GSTR-2B: an invoice of that month found there means the vendor filed; one missing after
the 11th of the next month means it did not. GSTR-3B (tax paid) stays unknown until a GSP
is connected, unless Finance has verified the vendor's proof for the month.

"Ask vendor to file / pay GST" is the Notification Center's own send of the GST reminder:
every problem invoice and every vendor to chase carries that reminder's key
(`POST /notifications/events/send` with `keys=[reminder_key]`), so the message, channels,
rules and delivery log stay in one place.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.payables.gst import HOLDABLE, IST, OK, _rows, mark_reconciled, reminder_key
from app.modules.payables.service import InvalidPayment, _audit
from app.modules.vendors.public import gstin_status, party_refs
from app.platform.audit.public import record

# An ARN is 15 characters (e.g. AA2410261234567); a challan CPIN is 14 digits. Both are
# letters and digits only.
ARN_PATTERN = re.compile(r"^[A-Z0-9]{10,20}$")
# Invoices of a month whose proof, once verified, makes them count as reconciled: the ones
# missing from GSTR-2B (or not yet checked). A value mismatch or a cancelled GSTIN stays.
PROOF_CLEARS = ("not_in_gstr2b", "awaiting_gstr1", "not_checked")
PROOF_COLUMNS = (
    "id, vendor_org_id, return_month, arn, note, status, submitted_by, submitted_at,"
    " decided_by, decided_at, reject_reason"
)


def today() -> date:
    return datetime.now(IST).date()


def recent_months(on: date | None = None) -> list[str]:
    """The last three return months before this one, oldest first (prototype)."""
    d = on or today()
    out = []
    y, m = d.year, d.month
    for _ in range(3):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y:04d}-{m:02d}")
    return list(reversed(out))


def _proof_view(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "vendor_org_id": row.vendor_org_id,
        "return_month": row.return_month,
        "arn": row.arn,
        "note": row.note,
        "status": row.status,
        "submitted_at": row.submitted_at,
        "decided_at": row.decided_at,
        "reject_reason": row.reject_reason,
    }


def _proofs(db: Session, vendor_org_id: uuid.UUID | None = None) -> list[Any]:
    return list(
        db.execute(
            text(
                f"SELECT {PROOF_COLUMNS} FROM gst_filing_proofs"  # noqa: S608 - fixed columns
                " WHERE (CAST(:v AS uuid) IS NULL OR vendor_org_id = :v)"
                " ORDER BY submitted_at DESC"
            ),
            {"v": vendor_org_id},
        ).all()
    )


def _latest(proofs: list[Any]) -> dict[tuple[uuid.UUID, str], Any]:
    """The proof that counts per vendor and month: the live one, else the last rejected."""
    out: dict[tuple[uuid.UUID, str], Any] = {}
    for p in proofs:  # newest first
        key = (p.vendor_org_id, p.return_month)
        if key not in out or (out[key].status == "rejected" and p.status != "rejected"):
            out[key] = p
    return out


def _month_status(rows: list[dict[str, Any]], proof: Any) -> dict[str, Any]:
    verified = proof is not None and proof.status == "verified"
    in_2b = any(r["tax_in_gstr2b_paise"] is not None for r in rows)
    statuses = {r["status"] for r in rows}
    if verified or in_2b:
        gstr1 = "filed"
    elif "not_in_gstr2b" in statuses:
        gstr1 = "not_filed"
    elif "awaiting_gstr1" in statuses:
        gstr1 = "due"
    else:
        gstr1 = None  # no invoice that month, or no GSTR-2B to tell
    return {
        "gstr1": gstr1,
        # Tax paid (GSTR-3B) is known only from a GSP, or from the vendor's verified proof.
        "gstr3b": "paid" if verified else None,
        "invoices": len(rows),
        "problems": sum(1 for r in rows if r["status"] not in OK),
        "proof": _proof_view(proof) if proof is not None else None,
    }


def _months_view(
    rows: list[dict[str, Any]], proofs: dict[tuple[uuid.UUID, str], Any], vendor: uuid.UUID
) -> list[dict[str, Any]]:
    by_month: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_month.setdefault(r["return_month"], []).append(r)
    months = recent_months()
    # Older months still holding problems are shown too, so nothing to chase is hidden.
    extra = sorted(
        m for m, rs in by_month.items() if m < months[0] and any(r["status"] not in OK for r in rs)
    )
    return [
        {"return_month": m, **_month_status(by_month.get(m, []), proofs.get((vendor, m)))}
        for m in [*extra, *months]
    ]


def vendor_compliance(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """The "Vendor GST compliance" tab: one line per vendor with invoices."""
    rows = _rows(db, actor.org_id)
    proofs = _latest(_proofs(db))
    by_vendor: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for r in rows:
        by_vendor.setdefault(r["vendor_org_id"], []).append(r)
    out = []
    for vendor, vrows in by_vendor.items():
        chase = [r for r in vrows if r["status"] in HOLDABLE and not r["paid"]]
        out.append(
            {
                "vendor_org_id": vendor,
                "vendor_name": vrows[0]["vendor_name"],
                "vendor_gstin": vrows[0]["vendor_gstin"],
                "gstin_status": gstin_status(db, vendor),
                "months": _months_view(vrows, proofs, vendor),
                "invoices": len(vrows),
                "itc_at_risk_paise": sum(r["itc_at_risk_paise"] for r in vrows),
                "proofs_to_verify": sum(
                    1 for (v, _), p in proofs.items() if v == vendor and p.status == "submitted"
                ),
                "reminder_key": reminder_key(vendor) if chase else None,
            }
        )
    return sorted(out, key=lambda v: (-v["itc_at_risk_paise"], (v["vendor_name"] or "").lower()))


def _proof(db: Session, proof_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {PROOF_COLUMNS} FROM gst_filing_proofs"  # noqa: S608 - fixed columns
            f" WHERE id = :id{' FOR UPDATE' if lock else ''}"
        ),
        {"id": proof_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def verify_proof(db: Session, actor: Principal, proof_id: uuid.UUID) -> dict[str, Any]:
    """Finance accepts the vendor's ARN / challan for the month: the vendor counts as having
    filed and paid for it, and its invoices of that month missing from GSTR-2B are marked
    reconciled (BR-505) with the ARN as the proof, which lifts their GST hold (BR-504)."""
    row = _proof(db, proof_id, lock=True)
    if row.status != "submitted":
        raise Conflict(f"this proof is already {row.status}")
    db.execute(
        text(
            "UPDATE gst_filing_proofs SET status = 'verified', decided_by = :u,"
            " decided_at = now() WHERE id = :id"
        ),
        {"u": actor.user_id, "id": proof_id},
    )
    cleared = []
    for r in _rows(db, actor.org_id, vendor_org_id=row.vendor_org_id):
        if r["return_month"] == row.return_month and r["status"] in PROOF_CLEARS:
            mark_reconciled(
                db,
                actor,
                r["source_module"],
                r["subject_type"],
                r["subject_id"],
                f"GST filing proof {row.arn} for {row.return_month} verified",
            )
            cleared.append(r["invoice_no"])
    _audit(
        db,
        actor,
        "gst_proof_verified",
        proof_id,
        vendor_org_id=row.vendor_org_id,
        return_month=row.return_month,
        arn=row.arn,
        invoices=cleared,
    )
    return {**_proof_view(_proof(db, proof_id)), "invoices_reconciled": cleared}


def reject_proof(db: Session, actor: Principal, proof_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Finance does not accept the proof (e.g. the ARN is not for this GSTIN or month); the
    vendor can upload another one."""
    why = (reason or "").strip()
    if not why:
        raise InvalidPayment("give the reason")
    row = _proof(db, proof_id, lock=True)
    if row.status != "submitted":
        raise Conflict(f"this proof is already {row.status}")
    db.execute(
        text(
            "UPDATE gst_filing_proofs SET status = 'rejected', decided_by = :u,"
            " decided_at = now(), reject_reason = :r WHERE id = :id"
        ),
        {"u": actor.user_id, "r": why[:500], "id": proof_id},
    )
    _audit(db, actor, "gst_proof_rejected", proof_id, return_month=row.return_month, reason=why)
    return _proof_view(_proof(db, proof_id))


# -- the vendor's side, working inside the company's records ---------------------------------

# What the vendor sees of its invoices: no hold reasons or the company's notes.
VENDOR_INVOICE_FIELDS = (
    "invoice_no",
    "invoice_date",
    "return_month",
    "taxable_paise",
    "tax_paise",
    "status",
    "status_label",
    "on_hold",
)


def for_vendor(db: Session, company_org_id: uuid.UUID, vendor_org_id: uuid.UUID) -> dict[str, Any]:
    """The vendor's GST tab for one company: its GSTIN, the return months with GSTR-1,
    GSTR-3B and the proof, and its invoices that are not reconciled."""
    rows = _rows(db, company_org_id, vendor_org_id=vendor_org_id)
    proofs = _proofs(db, vendor_org_id)
    ref = party_refs(db, company_org_id, [vendor_org_id]).get(vendor_org_id)
    months = _months_view(rows, _latest(proofs), vendor_org_id)
    for m in months:
        live = m["proof"] is not None and m["proof"]["status"] != "rejected"
        m["can_upload"] = not live and (m["gstr1"] in ("not_filed", "due") or m["problems"] > 0)
    return {
        "company_org_id": company_org_id,
        "gstin": ref.gstin if ref else None,
        "gstin_status": gstin_status(db, vendor_org_id),
        "months": months,
        "invoices_not_reconciled": [
            {k: r[k] for k in VENDOR_INVOICE_FIELDS} for r in rows if r["status"] not in OK
        ],
        "proofs": [_proof_view(p) for p in proofs],
    }


def submit_proof(
    db: Session,
    *,
    company_org_id: uuid.UUID,
    vendor_org_id: uuid.UUID,
    user_id: uuid.UUID,
    return_month: str,
    arn: str,
    note: str | None = None,
) -> dict[str, Any]:
    """The vendor uploads its filing acknowledgement (ARN) or challan (CPIN) for a month in
    which it billed the company. One live proof per month; a rejected one can be replaced."""
    code = re.sub(r"\s+", "", arn or "").upper()
    if not ARN_PATTERN.match(code):
        raise InvalidPayment("give the ARN or challan number (10 to 20 letters and digits)")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", return_month or ""):
        raise InvalidPayment("give the return month as YYYY-MM")
    if return_month > today().strftime("%Y-%m"):
        raise InvalidPayment("the return month cannot be in the future")
    rows = _rows(db, company_org_id, vendor_org_id=vendor_org_id)
    if not any(r["return_month"] == return_month for r in rows):
        raise InvalidPayment("you have no invoice to this company in that month")
    proof_id = uuid.uuid4()
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO gst_filing_proofs (id, org_id, vendor_org_id, return_month,"
                    " arn, note, submitted_by) VALUES (:id, :o, :v, :m, :a, :n, :u)"
                ),
                {
                    "id": proof_id,
                    "o": company_org_id,
                    "v": vendor_org_id,
                    "m": return_month,
                    "a": code,
                    "n": (note or "").strip()[:500] or None,
                    "u": user_id,
                },
            )
    except IntegrityError as exc:  # the unique index: a live proof for this month exists
        raise Conflict("a proof for this month is already with the company") from exc
    record(
        db,
        org_id=company_org_id,
        action="payables.gst_proof_submitted",
        actor_user_id=user_id,
        actor_org_id=vendor_org_id,
        subject_type="gst_filing_proof",
        subject_id=str(proof_id),
        data={"return_month": return_month, "arn": code},
    )
    return _proof_view(_proof(db, proof_id))
