"""Vendor Portal dashboard (screen 14): the vendor's own status at a glance and what it
must do next. Reads only the vendor's own rows (RLS), so nothing about other vendors or
other buyers can appear.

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
            text(
                "SELECT display_name, gstin, city, state, verification_status, verification_reason"
                " FROM vendor_profiles WHERE org_id = :o"
            ),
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
                "SELECT b.id, b.bank_name, b.account_last4, b.status, b.status_reason,"
                " b.is_primary,"
                " EXISTS (SELECT 1 FROM vendor_documents d WHERE d.bank_account_id = b.id"
                "   AND d.status IN ('pending_review', 'accepted')) AS has_cheque"
                " FROM vendor_bank_accounts b WHERE b.org_id = :o AND b.status <> 'inactive'"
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
                "SELECT id, doc_type, title, status, review_reason, valid_until"
                " FROM vendor_documents WHERE org_id = :o"
                " AND status NOT IN ('superseded', 'withdrawn') ORDER BY created_at"
            ),
            {"o": vendor},
        )
        .mappings()
        .all()
    )

    actions: list[dict[str, Any]] = []

    def act(kind: str, message: str, **ref: Any) -> None:
        actions.append({"kind": kind, "message": message, **{k: v for k, v in ref.items() if v}})

    status = profile["verification_status"]
    if status in ("suspended", "blacklisted"):
        act("verification", f"GoXL has {status} your account: {profile['verification_reason']}")
    current = {d["doc_type"] for d in documents if d["status"] in ("pending_review", "accepted")}
    if status == "pending_verification":
        for doc_type in compliance.REQUIRED_FOR_APPROVAL:
            if doc_type not in current:
                act(
                    "upload_document",
                    f"Upload your {LABEL[doc_type]} so GoXL can verify you",
                    doc_type=doc_type,
                )
    for d in documents:
        name = d["title"] or d["doc_type"].replace("_", " ")
        if d["status"] == "rejected":
            act(
                "document_rejected",
                f"GoXL rejected your {name}: {d['review_reason']}",
                document_id=d["id"],
            )
        elif d["valid_until"] and d["valid_until"] < date.today() and d["status"] == "accepted":
            act(
                "document_expired",
                f"Your {name} expired on {d['valid_until']:%d %b %Y}",
                document_id=d["id"],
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
        act("add_bank_account", "Add a bank account so buyers can pay you")
    for b in banks:
        acct = f"{b['bank_name']} XXXX{b['account_last4']}"
        if b["status"] == "rejected":
            act(
                "bank_rejected",
                f"GoXL rejected bank account {acct}: {b['status_reason']}",
                bank_account_id=b["id"],
            )
        elif b["status"] == "pending_verification" and not b["has_cheque"]:
            act("upload_cheque", f"Upload a cancelled cheque for {acct}", bank_account_id=b["id"])

    by_status: dict[str, int] = {}
    for r in relationships:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    return {
        "vendor": {k: profile[k] for k in ("display_name", "gstin", "city", "state")},
        "verification": {"status": status, "reason": profile["verification_reason"]},
        "buyers": {
            "total": len(relationships),
            "approved": by_status.get("approved", 0),
            "awaiting_buyer_approval": by_status.get("pending_approval", 0),
            "invitations": by_status.get("invited", 0),
            "info_requested": by_status.get("info_requested", 0),
            "suspended": by_status.get("suspended", 0),
        },
        "bank_accounts": {
            "verified": sum(b["status"] == "verified" for b in banks),
            "pending": sum(b["status"] == "pending_verification" for b in banks),
            "rejected": sum(b["status"] == "rejected" for b in banks),
            "primary_verified": any(b["is_primary"] and b["status"] == "verified" for b in banks),
        },
        "documents": {
            "accepted": sum(d["status"] == "accepted" for d in documents),
            "pending_review": sum(d["status"] == "pending_review" for d in documents),
            "rejected": sum(d["status"] == "rejected" for d in documents),
            "missing_for_verification": [
                t for t in compliance.REQUIRED_FOR_APPROVAL if t not in current
            ],
        },
        "procurement": dict.fromkeys(PROCUREMENT_COUNTS),
        "not_available_yet": list(PROCUREMENT_COUNTS),
        "action_required": actions,
    }
