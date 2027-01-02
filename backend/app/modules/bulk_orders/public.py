"""Public interface of Bulk Orders & Site Call-offs.

CAPABILITY
register_sites(reader)      the composition root gives the project's sites and stores
                            (Inventory & Assets); without it a project is one site
register_invoices(reader)   invoiced / paid per call-off PO (purchase invoices)
register_requisitions(reader)  the requisitions still waiting to be bought (RFQ Management)
called_off(db, ids)         requisitions a live call-off answers, with its purchase order
utilisation(db, actor)      the bulk order utilisation report's rows (Analytics & Reports)
site_in_use(db, store_id)   BR-007: why a site may not be switched off, or None
prepare(db, actor, fields)  check the contract of a bulk RFQ (RFQ Management)
create_from_award(db, org_id, award)  the bulk order an approved bulk award makes

Event `bulk_orders.call_off_released.v1` (one per call-off): call_off_id, call_off_number,
bulk_order_id, bulk_order_number, vendor_org_id, project_id, project_line_id, department_id,
item_id, item_code, description, uom, quantity, rate_paise, freight_paise, gst_bp,
advance_bp, credit_days, required_by, site_name, store_id, terms, released_by - everything
Purchase Orders needs to issue the call-off PO at the bulk rate. When it does, it is asked to
send `call_off_id` in `purchase_orders.po_issued`, and the call-off shows the PO number.
"""

from __future__ import annotations

from app.modules.bulk_orders.awards import create_from_award, prepare
from app.modules.bulk_orders.service import (
    CAPABILITY,
    called_off,
    register_invoices,
    register_requisitions,
    register_sites,
    site_in_use,
    utilisation,
)

__all__ = [
    "CAPABILITY",
    "called_off",
    "create_from_award",
    "prepare",
    "register_invoices",
    "register_requisitions",
    "register_sites",
    "site_in_use",
    "utilisation",
]
