"""Public interface of payables.

    CAPABILITY
    MODES                                         payment modes (code -> name)
    InvalidPayment
    post_bill(db, actor, *, vendor_org_id, entry_date, gross_paise, tds_paise, reference,
              particulars, project_id, source)    -> ledger entry ids
    reverse_bill(db, actor, entry_ids, reason)
    pay_bill(db, actor, *, vendor_org_id, amount_paise, kind, paid_on, mode, utr,
             project_id, purpose, source, approval_request_id) -> payment
    register_bill_source(module, source) / PendingBill
                                                  a module's unpaid bills for Bills & Payables
    register_accrual_source(module, source) / Accrual
                                                  delivered but not yet invoiced (screen 21)
    add_site_purchase_bill(db, actor, *, vendor_org_id, invoice_no, invoice_date,
              amount_paise, description, gst_rate_bp, project_id, note, hsn_sac)
                                                  a site purchase's bill for Accounts (BR-406)
    register_gst_invoice_source(module, source) / GstInvoice
                                                  a module's invoices for GST Verification
    register_retention_source(module, source)    retention held per vendor (party summary)
    pending_bills(db, actor, *, project_id, vendor_org_id)
                                                  every unpaid bill, most overdue first
    bills_summary(db, actor, project_id=None)     the Bills & Payables boxes: unpaid, overdue,
                                                  due soon and delivered but not invoiced
                                                  (the caller has checked `payables.view`)
    gst_vendors(db, actor)                        GST compliance and credit at risk per vendor
                                                  (the caller has checked `payables.view` /
                                                  `payables.gst.view`)
    by_code(db, actor)                            tax and value per HSN / SAC (same check)
    hold_reason(db, module, subject_type, subject_id) -> str | None
                                                  GST hold blocks payment approval (BR-504)

Bills are approved by the module that owns them; payables keeps the ledger and records the
payment to the vendor's bank account verified by this company (never sends money).
"""

from __future__ import annotations

from app.modules.payables.bills import (
    Accrual,
    PendingBill,
    add_site_purchase_bill,
    register_accrual_source,
    register_bill_source,
)
from app.modules.payables.bills import pending as pending_bills
from app.modules.payables.bills import summary as bills_summary
from app.modules.payables.gst import GstInvoice, by_code, hold_reason, register_gst_invoice_source
from app.modules.payables.gst_proofs import vendor_compliance as gst_vendors
from app.modules.payables.service import (
    CAPABILITY,
    MODES,
    InvalidPayment,
    pay_bill,
    post_bill,
    register_retention_source,
    reverse_bill,
)

__all__ = [
    "CAPABILITY",
    "MODES",
    "Accrual",
    "GstInvoice",
    "InvalidPayment",
    "PendingBill",
    "add_site_purchase_bill",
    "bills_summary",
    "by_code",
    "gst_vendors",
    "hold_reason",
    "pay_bill",
    "pending_bills",
    "post_bill",
    "register_accrual_source",
    "register_bill_source",
    "register_gst_invoice_source",
    "register_retention_source",
    "reverse_bill",
]
