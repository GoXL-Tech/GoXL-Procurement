"""Vendor Portal (journey PDF screen 14, prototype "RFQs & quotations" tab and dashboard).

The vendor's own screens. This module keeps no data of its own: the RFQs are the `rfq`
module's, the relationships are `vendors`'. It only decides what a signed-in vendor may see:

* only RFQs **released** to this vendor (never a draft or one pending release);
* only from a company that has **approved** this vendor right now — a suspended or
  blacklisted vendor sees none of that company's RFQs (R-103, R-205);
* each RFQ labelled with its own company, so a vendor working for several companies never
  mixes them up (R-104); the other vendors invited are never shown.

"My quotation" comes from Ayush's `quotations` module (contract X2): this vendor's own
quote on each RFQ, read through `quotations.public.quotes_for_vendor` (vendor context only).
The quote form itself is the quotations module's (`POST /quotations/rfqs/{id}/quote`).

Purchase orders come from Ayush's `purchase_orders` (contracts X3, X4) through
`purchase_orders.public.for_vendor`; acknowledging and dispatching are that module's
vendor routes. A purchase order is an issued contract, so it stays in the portal even if
the company later suspends the vendor (the goods are still owed and paid for).
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.db import set_tenant_context
from app.core.errors import NotAvailable
from app.core.principal import OrgKind, Principal
from app.modules.purchase_orders.public import for_vendor
from app.modules.quotations.public import quotes_for_vendor
from app.modules.rfq.public import invitations_for_vendor
from app.modules.vendor_portal import progress
from app.modules.vendors.public import (
    approved_companies,
    companies_of_vendor,
    own_letterhead,
    score_card,
)

MODULE = "vendor_portal"
CAPABILITY = "vendor_portal.core"
IST = ZoneInfo("Asia/Kolkata")
CLOSING_SOON_DAYS = 2
OPEN_PO = ("issued", "acknowledged")


def today() -> dt.date:
    return dt.datetime.now(IST).date()


def _my_quotes(db: Session) -> dict[uuid.UUID, dict[str, Any]]:
    """This vendor's live (not withdrawn) quote on each RFQ, keyed by RFQ id."""
    return {q["rfq_id"]: q for q in quotes_for_vendor(db) if q["status"] == "submitted"}


def _summary(q: dict[str, Any]) -> dict[str, Any]:
    """The "My quotation" cell: submitted, and at what rate (prototype `Submitted · rate`)."""
    return {
        "id": q["id"],
        "status": q["status"],
        "basic_rate_paise": q["basic_rate_paise"],
        "landed_rate_paise": q["landed_rate_paise"],
        "total_paise": q["total_paise"],
        "submitted_at": q["submitted_at"],
    }


def _view(
    row: dict[str, Any], company_name: str, on: dt.date, quote: dict[str, Any] | None
) -> dict[str, Any]:
    deadline: dt.date = row["quotation_deadline"]
    accepting = row["status"] == "open" and deadline >= on
    quantity: Decimal = row["quantity"]
    return {
        "id": row["id"],
        "number": row["number"],
        "package_id": row["package_id"],  # the same for RFQs sent together, quoted together
        "company_org_id": row["company_org_id"],
        "company_name": company_name,
        "description": row["description"],
        "category": row["category"],
        "quantity": str(quantity),
        "uom": row["uom"],
        "required_by": row["required_by"],
        "quotation_deadline": deadline,
        "commercial_terms": row["commercial_terms"],
        "issued_at": row["released_at"],
        "status": row["status"],
        # open, but the deadline has gone: the company has not closed it yet
        "deadline_passed": row["status"] == "open" and deadline < on,
        "accepting_quotes": accepting,
        "days_left": (deadline - on).days if accepting else None,
        "reminded_at": row["reminded_at"],
        "closed_at": row["closed_at"],
        # None = not submitted (prototype "Not submitted"); a quote is sealed (BR-304)
        "my_quotation": _summary(quote) if quote else None,
        "can_quote": accepting and quote is None,
    }


def invitations(
    db: Session,
    *,
    status: str | None = None,
    company_org_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """The "RFQs & quotations" tab. Vendor tenant context. `status`: "open" (still
    accepting quotes), "closed" (closed, or open with the deadline gone)."""
    companies = approved_companies(db)
    on = today()
    mine = _my_quotes(db)
    rows = [
        _view(r, companies[r["company_org_id"]], on, mine.get(r["id"]))
        for r in invitations_for_vendor(db)
        if r["company_org_id"] in companies
    ]
    if company_org_id is not None:
        rows = [r for r in rows if r["company_org_id"] == company_org_id]
    if status == "open":
        rows = [r for r in rows if r["accepting_quotes"]]
    elif status == "closed":
        rows = [r for r in rows if not r["accepting_quotes"]]
    return rows


def invitation(db: Session, rfq_id: uuid.UUID) -> dict[str, Any]:
    """One RFQ. Not released to this vendor, or from a company that no longer approves it:
    404, never 403, so the vendor cannot learn that it exists."""
    for row in invitations(db):
        if row["id"] == rfq_id:
            return row
    raise NotAvailable()


def dashboard(db: Session, principal: Principal) -> dict[str, Any]:
    """The vendor dashboard's boxes and its "Action required" list (prototype)."""
    rows = invitations(db)
    orders = purchase_orders(db, principal)
    accepting = [r for r in rows if r["accepting_quotes"]]
    # Prototype: a "new RFQ invitation" is one still open that this vendor has not quoted.
    pending = [r for r in accepting if r["my_quotation"] is None]
    actions = []
    for r in sorted(pending, key=lambda x: (x["quotation_deadline"], x["number"])):
        reminded = r["reminded_at"] is not None
        actions.append(
            {
                "kind": "rfq_reminder" if reminded else "rfq_new",
                "title": f"{'Reminder' if reminded else 'New RFQ'} {r['number']}",
                "detail": f"{r['company_name']} · {r['description']} · quote by "
                f"{r['quotation_deadline'].strftime('%d %b %Y')}",
                "rfq_id": r["id"],
                "link_path": f"/portal/rfqs/{r['id']}",
            }
        )
    for o in orders:
        if o["can_acknowledge"]:
            actions.append(
                {
                    "kind": "po_acknowledge",
                    "title": f"Acknowledge {o['number']}",
                    "detail": f"{o['company_name']} · value {o['total_paise'] / 100:,.2f}",
                    "po_id": o["id"],
                    "link_path": f"/portal/purchase-orders/{o['id']}",
                }
            )
    for o in orders:
        if o["can_invoice"]:
            actions.append(
                {
                    "kind": "invoice_due",
                    "title": f"Invoice due · {o['number']}",
                    "detail": f"{o['company_name']} · goods accepted - invoice can be raised",
                    "po_id": o["id"],
                    "link_path": f"/invoices/me/orders/{o['id']}",
                }
            )
    # prototype "Negotiation requests" box and "Revised rate requested" task; None when
    # Negotiation & Auction is not installed
    negotiations = progress.negotiation_requests(db)
    for x in [r for r in negotiations or [] if r["open"]]:
        closes = dt.datetime.fromisoformat(x["deadline_at"]).astimezone(IST)
        round_name = "Reverse auction" if x["kind"] == "auction" else "Negotiation"
        actions.append(
            {
                "kind": "negotiation_bid",
                "title": f"Revised rate requested · {x['rfq_number']}",
                "detail": f"{x['company_name']} · {round_name} round {x['round_no']}"
                f" closes {closes.strftime('%d %b %Y %H:%M')}",
                "round_id": x["round_id"],
                "link_path": "/negotiations/me/requests",
            }
        )
    live = [o for o in orders if o["status"] != "cancelled"]
    invoices = progress.my_invoices(db)
    return {
        "new_rfq_invitations": len(pending),
        "open_rfqs": sum(1 for r in rows if r["status"] == "open"),
        "closing_soon": sum(1 for r in accepting if r["days_left"] <= CLOSING_SOON_DAYS),
        # all time, on RFQs from companies that approve this vendor now
        "quotations_submitted": sum(1 for r in rows if r["my_quotation"] is not None),
        "companies": len({r["company_org_id"] for r in rows}),
        # prototype "Awarded POs" (count and value) and "Deliveries scheduled" (open POs)
        "awarded_pos": len(live),
        "awarded_value_paise": sum(int(o["total_paise"]) for o in live),
        "deliveries_scheduled": sum(1 for o in live if o["status"] in OPEN_PO),
        # prototype "Invoices submitted" with how many are paid; None without the module
        "invoices_submitted": None if invoices is None else len(invoices),
        "invoices_paid": None
        if invoices is None
        else sum(1 for i in invoices if i["status"] == "paid"),
        # prototype "Buyer rating" (overall /100, on-time %): the VP-1 score, per company
        "negotiation_requests": None
        if negotiations is None
        else sum(1 for r in negotiations if r["open"]),
        "buyer_rating": _ratings(db, principal, orders),
        "not_available": [
            "buyer_rating.price: the price part compares a vendor's quote with every other"
            " quote, which a vendor may not see, so the rating here is delivery, quality"
            " and terms"
        ],
        "action_required": actions,
    }


def _payment_terms(advance_bp: int, credit_days: int) -> str:
    """Prototype quotation document: "30% advance, balance 30 days from invoice"."""
    advance = f"{Decimal(advance_bp) / 100:g}% advance, balance " if advance_bp else ""
    return advance + (f"{credit_days} days from invoice" if credit_days else "against delivery")


def quotations(db: Session) -> list[dict[str, Any]]:
    """This vendor's quotes, newest first, each with its RFQ and company (only RFQs the
    vendor may still see, as everywhere in the portal)."""
    rfqs = {r["id"]: r for r in invitations(db)}
    out = []
    for q in quotes_for_vendor(db):
        rfq = rfqs.get(q["rfq_id"])
        if rfq is None:
            continue
        out.append(
            {
                **q,
                "quantity": str(q["quantity"]),
                "rfq_number": rfq["number"],
                "company_org_id": rfq["company_org_id"],
                "company_name": rfq["company_name"],
                "description": rfq["description"],
                "uom": rfq["uom"],
                "rfq_status": rfq["status"],
                "valid_till": (q["submitted_at"].astimezone(IST).date())
                + dt.timedelta(days=int(q["validity_days"])),
            }
        )
    return out


def quotation_document(db: Session, quotation_id: uuid.UUID) -> dict[str, Any]:
    """Everything the prototype's quotation PDF shows: the vendor's letterhead, the RFQ
    reference, the line, freight, other charges, GST, total, delivery, payment terms,
    technical compliance and make. Not this vendor's, or not visible: 404."""
    q = next((x for x in quotations(db) if x["id"] == quotation_id), None)
    if q is None:
        raise NotAvailable()
    basic = int(q["landed_value_paise"]) - int(q["freight_paise"]) - int(q["other_charges_paise"])
    return {
        "from": own_letterhead(db),
        "to": {"company_org_id": q["company_org_id"], "company_name": q["company_name"]},
        "reference": q["rfq_number"],
        "date": q["submitted_at"].astimezone(IST).date(),
        "validity_days": q["validity_days"],
        "valid_till": q["valid_till"],
        "subject": f"Offer against RFQ {q['rfq_number']} - {q['description']}",
        "line": {
            "description": q["description"],
            "make_brand": q["make_brand"],
            "quantity": q["quantity"],
            "uom": q["uom"],
            "rate_paise": q["basic_rate_paise"],
            "amount_paise": basic,
        },
        "freight_paise": q["freight_paise"],
        "other_charges_paise": q["other_charges_paise"],
        "gst_bp": q["gst_bp"],
        "gst_amount_paise": q["gst_amount_paise"],
        "total_paise": q["total_paise"],
        "delivery": f"{q['delivery_days']} days from PO date",
        "payment_terms": _payment_terms(int(q["advance_bp"]), int(q["credit_days"])),
        "technical_compliance": q["technical_compliance"],
        "remarks": q["remarks"],
        "status": q["status"],
    }


# -- purchase orders (contracts X3, X4 with Ayush's purchase_orders) -----------------------


def _ratings(
    db: Session, principal: Principal, orders: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """VP-1 as this vendor can see it: delivery, quality and terms on its own orders, per
    company and overall (price is left out; see `not_available`). None with no order."""
    by_company: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for o in orders:
        by_company.setdefault(o["company_org_id"], []).append(o)
    if not by_company:
        return None
    on = today()
    companies = []
    every: list[dict[str, Any]] = []
    known: dict[str, list[dict[str, Any]]] | None = {}
    for company, mine in by_company.items():
        set_tenant_context(db, org_id=company, org_kind=OrgKind.BUYER, user_id=principal.user_id)
        try:
            got = progress.deliveries(db, company, [str(o["id"]) for o in mine])
        finally:
            set_tenant_context(
                db, org_id=principal.org_id, org_kind=OrgKind.VENDOR, user_id=principal.user_id
            )
        card = score_card(mine, got, None, on)
        companies.append(
            {"company_org_id": company, "company_name": mine[0]["company_name"], **card}
        )
        every += mine
        if got is None or known is None:
            known = None
        else:
            known.update(got)
    overall = score_card(every, known, None, on)
    return {**overall, "companies": sorted(companies, key=lambda c: c["company_name"] or "")}


def _order(o: dict[str, Any], companies: dict[uuid.UUID, str], on: dt.date) -> dict[str, Any]:
    lines = o["lines"]
    status = o["status"]
    return {
        **o,
        "company_name": companies.get(o["company_org_id"]),
        "description": lines[0]["description"] if lines else None,
        "quantity": lines[0]["quantity"] if lines else None,
        "uom": lines[0]["uom"] if lines else None,
        "payment_terms": _payment_terms(int(o["advance_bp"]), int(o["credit_days"])),
        "overdue": status in OPEN_PO and o["delivery_due"] is not None and o["delivery_due"] < on,
        # Filled by `_progress` from the company's goods receipt and invoices; unknown
        # (None) where the company does not run those modules, never a made-up zero.
        "received_quantity": None,
        "invoiced_quantity": None,
        "to_invoice_quantity": None,
        "can_invoice": False,
        "can_acknowledge": status == "issued",
        # prototype: "Mark dispatched" once acknowledged and not yet dispatched
        "can_dispatch": status == "acknowledged" and o["dispatched_on"] is None,
    }


def _in_company(
    db: Session, principal: Principal, company: uuid.UUID, po_ids: list[str]
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """Read the received and invoiced quantities of the vendor's own orders inside the
    buying company's records, then return to the vendor's own context."""
    set_tenant_context(db, org_id=company, org_kind=OrgKind.BUYER, user_id=principal.user_id)
    try:
        return (
            progress.by_line("received", db, company, po_ids),
            progress.by_line("invoiced", db, company, po_ids),
        )
    finally:
        set_tenant_context(
            db, org_id=principal.org_id, org_kind=OrgKind.VENDOR, user_id=principal.user_id
        )


QTY = Decimal("0.001")


def _q(value: Decimal) -> str:
    return str(value.quantize(QTY))


def _sum(lines: list[dict[str, Any]], key: str) -> str:
    return _q(sum((Decimal(line[key]) for line in lines), Decimal(0)))


def _progress(db: Session, principal: Principal, rows: list[dict[str, Any]]) -> None:
    """Prototype "Received" column and "Invoice due": accepted at goods receipt, invoiced
    (any invoice not returned), and what can still be invoiced, per line and per order."""
    by_company: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for o in rows:
        by_company.setdefault(o["company_org_id"], []).append(o)
    for company, orders in by_company.items():
        received, invoiced = _in_company(db, principal, company, [str(o["id"]) for o in orders])
        for o in orders:
            lines = o["lines"]
            for line in lines:
                key = f"{o['id']}:{line['line_ref']}"
                got = None if received is None else Decimal(received.get(key, "0"))
                done = None if invoiced is None else Decimal(invoiced.get(key, "0"))
                line["received_quantity"] = None if got is None else _q(got)
                line["invoiced_quantity"] = None if done is None else _q(done)
                line["to_invoice_quantity"] = (
                    None
                    if got is None or done is None
                    else _q(max(Decimal(0), min(Decimal(line["quantity"]), got) - done))
                )
            if received is not None:
                o["received_quantity"] = _sum(lines, "received_quantity")
            if invoiced is not None:
                o["invoiced_quantity"] = _sum(lines, "invoiced_quantity")
            if received is not None and invoiced is not None:
                o["to_invoice_quantity"] = _sum(lines, "to_invoice_quantity")
                o["can_invoice"] = (
                    o["status"] != "cancelled" and Decimal(o["to_invoice_quantity"]) > 0
                )


def purchase_orders(
    db: Session, principal: Principal, *, status: str | None = None
) -> list[dict[str, Any]]:
    """The "Purchase orders" tab: this vendor's orders, newest first, each with its company.
    `status`: "open" (issued or acknowledged), "closed", "cancelled"."""
    companies = companies_of_vendor(db)
    on = today()
    rows = [_order(o, companies, on) for o in for_vendor(db, principal)]
    _progress(db, principal, rows)
    rows.sort(key=lambda o: o["issued_at"], reverse=True)
    if status == "open":
        rows = [o for o in rows if o["status"] in OPEN_PO]
    elif status is not None:
        rows = [o for o in rows if o["status"] == status]
    return rows


def purchase_order(db: Session, principal: Principal, po_id: uuid.UUID) -> dict[str, Any]:
    """One of this vendor's orders; anyone else's is 404."""
    for o in purchase_orders(db, principal):
        if o["id"] == po_id:
            return o
    raise NotAvailable()
