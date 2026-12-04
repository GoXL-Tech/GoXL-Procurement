"""Public interface of payables.

    CAPABILITY
    MODES                                         payment modes (code -> name)
    InvalidPayment
    post_bill(db, actor, *, vendor_org_id, entry_date, gross_paise, tds_paise, reference,
              particulars, project_id, source)    -> ledger entry ids
    reverse_bill(db, actor, entry_ids, reason)
    pay_bill(db, actor, *, vendor_org_id, amount_paise, kind, paid_on, mode, utr,
             project_id, purpose, source, approval_request_id) -> payment

Bills are approved by the module that owns them; payables keeps the ledger and records the
payment to the vendor's bank account verified by this company (never sends money).
"""

from __future__ import annotations

from app.modules.payables.service import (
    CAPABILITY,
    MODES,
    InvalidPayment,
    pay_bill,
    post_bill,
    reverse_bill,
)

__all__ = ["CAPABILITY", "MODES", "InvalidPayment", "pay_bill", "post_bill", "reverse_bill"]
