"""Public interface of Receive Material (every module may use it).

    CAPABILITY                         the licence this module needs
    received_by_order(db, po_ids=None) accepted quantity per purchase order line,
                                       {"<po_id>:<line_ref>": "qty"} (own company)

Events: `receiving.grn_recorded` (v1) with the GRN, its order and line, vendor, project,
store, received / rejected / accepted quantity and date, for the three-way match and the
purchase order's received figure.
"""

from __future__ import annotations

from app.modules.receiving.service import CAPABILITY, received_by_order

__all__ = ["CAPABILITY", "received_by_order"]
