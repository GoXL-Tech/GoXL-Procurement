"""Public interface of purchase invoices (every module may use it).

    CAPABILITY                            the licence this module needs
    listing(db, actor, ...)               the invoices this person may see, newest first
                                          (it checks their permission itself)
    match(db, invoice_id)                 BR-501 as it stands now: PO, GRN and invoice
    summary(db, actor)                    "Invoices to action" (with mismatches) for the
                                          PO screen's count box
    invoiced_by_order(db, po_ids=None)    invoiced quantity per purchase order line,
                                          {"<po_id>:<line_ref>": "qty"} (own company)
    billed_by_order(db, po_ids)           invoiced and paid amounts per purchase order
                                          (incl. GST), own company
    for_vendor(db)                        vendor context: this vendor's own invoices
    invoiced_spend(db)                    verified purchase invoices per project and month
                                          (incl. GST, taxable, paid), own company

Events (v1): `invoices.invoice_submitted`, `invoices.mismatch_found` (three-way match
failed: invoice, PO, vendor, project, amount, issues), `invoices.invoice_verified`,
`invoices.invoice_paid`.

Bills & Payables and GST Verification receive the invoices through their registries.
"""

from __future__ import annotations

from app.modules.invoices.service import (
    CAPABILITY,
    billed_by_order,
    for_vendor,
    invoiced_by_order,
    invoiced_spend,
    listing,
    match,
    summary,
)

__all__ = [
    "CAPABILITY",
    "billed_by_order",
    "for_vendor",
    "invoiced_by_order",
    "invoiced_spend",
    "listing",
    "match",
    "summary",
]
