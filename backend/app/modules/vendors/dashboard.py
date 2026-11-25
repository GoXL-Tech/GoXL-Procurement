"""Vendor Portal dashboard (screen 14): the vendor's own status with each company it works
with, and what it must do next. Reads only the vendor's own rows (RLS), so nothing about
other vendors appears, and each company's decisions are shown only to this vendor.

The procurement counts on the reference screen (new RFQ invitations, open RFQs,
quotations submitted, negotiation requests, awarded POs, deliveries, invoices, buyer
rating) come from modules not built yet (rfq, quotations, negotiation, purchase_orders,
grn, invoices). They are returned as null and listed under `not_available_yet`, never as
zeros, so a screen cannot show a misleading "0".
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.vendors import compliance

PROCUREMENT_COUNTS = (
    "new_rfq_invitations",
    "open_rfqs",
    "quotations_submitted",
    "negotiation_requests",
    "awarded_pos",
    "deliveries_scheduled",
    "invoices_submitted",
    "buyer_rating",
)
LABEL = {"gst_certificate": "GST certificate", "pan_card": "PAN card"}


def dashboard(db: Session, principal: Principal) -> dict[str, Any]:
    vendor = principal.org_id
    profile = (
        db.execute(
            text("SELECT display_name, gstin, city, state FROM vendor_profiles WHERE org_id = :o"),
            {"o": vendor},
        )
        .mappings()
        .one()
    )
    relationships = (
        db.execute(
            text(
                "SELECT id, buyer_name, status, status_reason FROM buyer_vendor_relationships"
                " WHERE vendor_org_id = :o ORDER BY updated_at DESC"
            ),
            {"o": vendor},
        )
        .mappings()
        .all()
    )
    banks = (
        db.execute(
            text(
                "SELECT b.id, b.bank_name, b.account_last4, b.is_primary,"
                " EXISTS (SELECT 1 FROM vendor_documents d WHERE d.bank_account_id = b.id"
                "   AND d.status = 'current') AS has_cheque"
                " FROM vendor_bank_accounts b WHERE b.org_id = :o AND b.status = 'active'"
                " ORDER BY b.created_at"
            ),
            {"o": vendor},
        )
        .mappings()
        .all()
    )
    documents = (
        db.execute(
            text(
                "SELECT id, doc_type, title, valid_until FROM vendor_documents"
                " WHERE org_id = :o AND status = 'current' ORDER BY created_at"
            ),
            {"o": vendor},
        )
        .mappings()
        .all()
    )
    current = {d["id"]: d for d in documents}
    doc_rejections = (
        db.execute(
            text(
                "SELECT v.vendor_document_id, r.buyer_name, v.reason"
                " FROM vendor_document_reviews v JOIN buyer_vendor_relationships r"
                "   ON r.org_id = v.org_id AND r.vendor_org_id = v.vendor_org_id"
                " WHERE v.vendor_org_id = :o AND v.decision = 'rejected' ORDER BY v.reviewed_at"
            ),
            {"o": vendor},
        )
        .mappings()
        .all()
    )
    bank_checks = (
        db.execute(
            text(
                "SELECT c.bank_account_id, c.decision, c.reason, r.buyer_name"
                " FROM vendor_bank_account_checks c JOIN buyer_vendor_relationships r"
                "   ON r.org_id = c.org_id AND r.vendor_org_id = c.vendor_org_id"
                " WHERE c.vendor_org_id = :o ORDER BY c.checked_at"
            ),
            {"o": vendor},
        )
        .mappings()
        .all()
    )

    actions: list[dict[str, Any]] = []

    def act(kind: str, message: str, **ref: Any) -> None:
        actions.append({"kind": kind, "message": message, **{k: v for k, v in ref.items() if v}})

    have = {d["doc_type"] for d in documents}
    for doc_type in compliance.REQUIRED_FOR_CHECK:
        if doc_type not in have:
            act(
                "upload_document",
                f"Upload your {LABEL[doc_type]}; companies need it to approve you",
                doc_type=doc_type,
            )
    for d in documents:
        if d["valid_until"] and d["valid_until"] < date.today():
            name = d["title"] or d["doc_type"].replace("_", " ")
            act(
                "document_expired",
                f"Your {name} expired on {d['valid_until']:%d %b %Y}",
                document_id=d["id"],
            )
    for rej in doc_rejections:
        doc = current.get(rej["vendor_document_id"])
        if doc is None:  # already replaced or withdrawn
            continue
        name = doc["title"] or doc["doc_type"].replace("_", " ")
        act(
            "document_rejected",
            f"{rej['buyer_name']} rejected your {name}: {rej['reason']}",
            document_id=doc["id"],
        )
    for r in relationships:
        if r["status"] == "invited":
            act(
                "invitation",
                f"{r['buyer_name']} invited you to become their vendor",
                relationship_id=r["id"],
            )
        elif r["status"] == "info_requested":
            act(
                "info_requested",
                f"{r['buyer_name']} asked for more information: {r['status_reason']}",
                relationship_id=r["id"],
            )
    if not banks:
        act("add_bank_account", "Add a bank account so companies can pay you")
    active = {b["id"]: b for b in banks}
    for b in banks:
        if not b["has_cheque"]:
            act(
                "upload_cheque",
                f"Upload a cancelled cheque for {b['bank_name']} XXXX{b['account_last4']}",
                bank_account_id=b["id"],
            )
    for c in bank_checks:
        acct = active.get(c["bank_account_id"])
        if acct is not None and c["decision"] == "rejected":
            act(
                "bank_rejected",
                f"{c['buyer_name']} rejected bank account {acct['bank_name']} "
                f"XXXX{acct['account_last4']}: {c['reason']}",
                bank_account_id=acct["id"],
            )

    by_status: dict[str, int] = {}
    for r in relationships:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    return {
        "vendor": dict(profile),
        "companies": {
            "total": len(relationships),
            "approved": by_status.get("approved", 0),
            "being_checked": by_status.get("pending_check", 0),
            "awaiting_final_approval": by_status.get("pending_approval", 0),
            "invitations": by_status.get("invited", 0),
            "info_requested": by_status.get("info_requested", 0),
            "suspended": by_status.get("suspended", 0),
        },
        "bank_accounts": {
            "active": len(banks),
            "verified_by_companies": len(
                {c["bank_account_id"] for c in bank_checks if c["decision"] == "verified"}
                & set(active)
            ),
        },
        "documents": {
            "current": len(documents),
            "missing": [t for t in compliance.REQUIRED_FOR_CHECK if t not in have],
        },
        "procurement": dict.fromkeys(PROCUREMENT_COUNTS),
        "not_available_yet": list(PROCUREMENT_COUNTS),
        "action_required": actions,
    }
