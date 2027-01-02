"""The screen's count boxes and the in-charge's queue across all three kinds of receipt.

Prototype: "GRNs recorded" (material and service), "Site purchases", and "Awaiting your
confirmation" (material GRNs, service GRNs and site receipts) for the engineering in-charge.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.receiving import routing, service, service_grn, site_purchases
from app.modules.receiving.service import CONFIRM


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    out = service.summary(db, actor, project_id)
    services = service.of_project(service_grn.service_grns(db, actor), project_id)
    sites = service.of_project(site_purchases.site_purchases(db, actor), project_id)
    out["material_grns_recorded"] = out["grns_recorded"]
    out["service_grns_recorded"] = len(services)
    out["grns_recorded"] += len(services)
    out["site_purchases"] = len(sites)
    if CONFIRM in actor.permissions or routing.heads_any(db, actor):
        out["awaiting_confirmation"] = len(service.of_project(confirmations(db, actor), project_id))
    return out


def confirmations(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Tab "For in-charge confirmation": everything recorded and not yet confirmed."""
    out: list[dict[str, Any]] = [
        {
            "kind": "material_grn",
            "id": g["id"],
            "number": g["number"],
            "project_id": g["project_id"],
            "reference": g["po_number"],
            "detail": f"{g['item_code'] or ''} {g['qty_accepted']} accepted".strip(),
            "recorded_by": g["recorded_by"],
            "date": g["received_on"],
        }
        for g in service.grns(db, actor, awaiting_confirmation=True)
    ]
    out += [
        {
            "kind": "service_grn",
            "id": g["id"],
            "number": g["number"],
            "project_id": g["project_id"],
            "reference": g["order_no"],
            "detail": f"{len(g['lines'])} line(s)",
            "recorded_by": g["recorded_by"],
            "date": g["received_on"],
        }
        for g in service_grn.service_grns(db, actor, awaiting_confirmation=True)
    ]
    out += [
        {
            "kind": "site_purchase",
            "id": s["id"],
            "number": s["number"],
            "project_id": s["project_id"],
            "reference": s["bill_no"],
            "detail": f"{s['description'][:50]} - Rs {s['total_paise'] / 100:,.2f}",
            "recorded_by": s["recorded_by"],
            "date": s["challan_date"],
        }
        for s in site_purchases.site_purchases(db, actor, awaiting_confirmation=True)
    ]
    out.sort(key=lambda x: (x["date"], x["number"]), reverse=True)
    return out
