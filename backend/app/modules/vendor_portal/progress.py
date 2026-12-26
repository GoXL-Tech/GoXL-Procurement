"""What has happened to the vendor's orders since they were issued: received and invoiced.

The prototype's "Purchase orders" tab shows "Received" (accepted at goods receipt out of
the order quantity), and its dashboard shows "Invoices submitted" with how many are paid
and an "Invoice due" task when accepted goods have not yet been invoiced.

Those figures belong to Receive Material and to purchase invoices, both optional modules
that the portal does not depend on (a company may run the portal without them). So the
composition root (`app.main.wire_vendor_portal`) registers one reader each:

    received(db, company_org_id, po_ids)  -> {"<po_id>:<line_ref>": "qty"} | None
    invoiced(db, company_org_id, po_ids)  -> {"<po_id>:<line_ref>": "qty"} | None
    my_invoices(db)                       -> list of the vendor's invoices | None
    negotiation_requests(db)              -> the vendor's negotiation rounds | None
    deliveries(db, company_org_id, po_ids) -> {po_id: [{received_on, received, accepted}]}
                                             | None, for the buyer rating (VP-1)

`received` and `invoiced` are called inside the buying company's records (the portal
switches context for the vendor's own orders only, then switches back); `my_invoices` in
the vendor's own context. A reader that is not wired, or whose module the company has not
licensed, answers None, and the portal shows the figure as unknown, never as zero.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

READERS = ("received", "invoiced", "my_invoices", "deliveries", "negotiation_requests")
_READERS: dict[str, Callable[..., Any]] = {}


def register(name: str, reader: Callable[..., Any]) -> None:
    if name not in READERS:
        raise ValueError(f"unknown reader {name!r}")
    _READERS[name] = reader


def unregister(name: str) -> None:
    _READERS.pop(name, None)


def by_line(
    name: str, db: Session, company_org_id: uuid.UUID, po_ids: list[str]
) -> dict[str, str] | None:
    reader = _READERS.get(name)
    return None if reader is None else reader(db, company_org_id, po_ids)


def deliveries(
    db: Session, company_org_id: uuid.UUID, po_ids: list[str]
) -> dict[str, list[dict[str, Any]]] | None:
    reader = _READERS.get("deliveries")
    return None if reader is None else reader(db, company_org_id, po_ids)


def negotiation_requests(db: Session) -> list[dict[str, Any]] | None:
    reader = _READERS.get("negotiation_requests")
    return None if reader is None else reader(db)


def my_invoices(db: Session) -> list[dict[str, Any]] | None:
    reader = _READERS.get("my_invoices")
    return None if reader is None else reader(db)
