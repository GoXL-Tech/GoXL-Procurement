"""Bulk Orders & Site Call-offs (prototype screen "bulk", `p-bulk`).

A bulk order buys one material from one vendor in a large quantity at a volume rate (a
multi-site rate contract), valid till a date. Procurement assigns its quantity to sites;
site teams call off what they need, when they need it, and each call-off becomes a
purchase order at the bulk rate. The vendor bills only what was called off.

Rules (prototype, role-screen-access.md, business rules):

* Placing: vendor approved by the company; the material from Material Master; quantity and
  rate above zero; valid-till in the future; the site allocations never above the total.
  Above the company's bulk approval limit (`workflow.bulk_limit`, the prototype's
  `DB.bulkLimit()`) the order waits for approval on the company's `order` ladder; at or
  below it the order is active at once (prototype "auto (below approval limit)").
* Allocating: a site's quantity can go up or down but never below what it has already
  called off, and the total never above the order less the closed balance (BR-407).
* Calling off: only on an active order (approved, not expired, not closed, balance left);
  only within the site's balance (BR-407); at least the minimum call-off, or the site's
  whole balance when that is smaller; needed no sooner than the call-off notice allows;
  only by someone who can see the site's project.
* Closing: Procurement closes the unreleased balance; call-offs already made are not
  touched (prototype "Close remaining balance").

Status, as the prototype derives it: closed, pending approval, rejected, fully released
(no balance), expired (valid-till passed), else active.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.modules.materials.public import approved_left, get_item, project_items
from app.modules.vendors.public import party_refs
from app.platform.audit.public import record
from app.platform.projects.public import department as get_department
from app.platform.projects.public import get as get_project
from app.platform.projects.public import listing as project_listing
from app.platform.projects.public import sees_every_project, visible
from app.platform.workflow import public as workflow

MODULE = "bulk_orders"
CAPABILITY = "bulk_orders.core"
QTY = Decimal("0.001")
MAX_ALLOCATIONS = 100

# Sites come from Inventory & Assets (the project's stores and sites), which this module
# does not depend on. `app.main.wire_bulk_orders` registers the reader; without it (or
# without the Inventory licence) a project is allocated as one site named after it, as the
# prototype does for a project with no sites listed (`p.sites || [p.location]`).
SiteReader = Callable[[Session, uuid.UUID, uuid.UUID], list[dict[str, Any]] | None]
_sites: SiteReader | None = None


def register_sites(reader: SiteReader | None) -> None:
    global _sites
    _sites = reader


# Invoiced and paid amounts per call-off PO come from purchase invoices, also optional and
# not a dependency. `app.main.wire_bulk_orders` registers the reader; without it (or the
# licence) "Invoiced", "Paid" and "Not yet invoiced" are None, never a made-up zero.
InvoiceReader = Callable[[Session, uuid.UUID, list[str]], dict[str, dict[str, int]] | None]
_invoices: InvoiceReader | None = None


def register_invoices(reader: InvoiceReader | None) -> None:
    global _invoices
    _invoices = reader


# A call-off may answer a requisition that still waits for Procurement. The list of those is
# RFQ Management's ("Requisition queue"), which this module does not depend on either.
RequisitionReader = Callable[[Session, Principal], list[dict[str, Any]]]
_waiting: RequisitionReader | None = None


def register_requisitions(reader: RequisitionReader | None) -> None:
    global _waiting
    _waiting = reader


class InvalidBulkOrder(ValueError):
    pass


def _qty(value: Any, what: str = "quantity") -> Decimal:
    try:
        q = Decimal(str(value)).quantize(QTY)
    except (InvalidOperation, ValueError) as exc:
        raise InvalidBulkOrder(f"unreadable {what} {value!r}") from exc
    if q < 0 or not q.is_finite():
        raise InvalidBulkOrder(f"{what} cannot be negative")
    return q


def _s(q: Decimal) -> str:
    return str(q.quantize(QTY))


def _money(qty: Decimal, paise: int) -> int:
    return int((qty * paise).to_integral_value(rounding=ROUND_HALF_UP))


def _gst(value: int, bp: int) -> int:
    return int((Decimal(value) * bp / 10000).to_integral_value(rounding=ROUND_HALF_UP))


def today() -> date:
    return date.today()


def _audit(db: Session, actor: Principal, action: str, kind: str, sid: Any, **data: Any) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=f"bulk_orders.{action}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type=kind,
        subject_id=str(sid),
        data={
            "ref": db.scalar(text("SELECT number FROM bulk_orders WHERE id = :i"), {"i": sid}),
            **{
                k: str(v) if isinstance(v, uuid.UUID | Decimal | date) else v
                for k, v in data.items()
            },
        },
    )


def payment_terms(advance_bp: int, credit_days: int) -> str:
    """The prototype's wording: "10% advance, balance 45 days from invoice"."""
    advance = f"{Decimal(advance_bp) / 100:g}% advance, balance " if advance_bp else ""
    return advance + (f"{credit_days} days from invoice" if credit_days else "against delivery")


# -- reading -----------------------------------------------------------------------------------

ORDER_COLUMNS = (
    "id, number, item_id, item_code, description, uom, reference_project_id, vendor_org_id,"
    " quantity, rate_paise, reference_rate_paise, gst_bp, freight_per_unit_paise, advance_bp,"
    " credit_days, valid_till, call_off_notice_days, min_call_off_qty, terms, status,"
    " approval_request_id, approved_at, closed_qty, close_reason, closed_by, closed_at,"
    " created_by, created_at, rfq_id, rfq_number"
)


def _row(db: Session, order_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {ORDER_COLUMNS} FROM bulk_orders WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": order_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def _sync(db: Session, row: Any) -> Any:
    """Bring a pending order up to date with its approval request."""
    if row.status != "pending_approval" or row.approval_request_id is None:
        return row
    req = workflow.for_subject(
        db, owner_module=MODULE, subject_type="bulk_order", subject_id=str(row.id)
    )
    if req is None:
        return row
    if req["status"] == "approved":
        db.execute(
            text(
                "UPDATE bulk_orders SET status = 'active', approved_at = now(), updated_at = now()"
                " WHERE id = :id AND status = 'pending_approval'"
            ),
            {"id": row.id},
        )
    elif req["status"] in ("rejected", "withdrawn"):
        db.execute(
            text(
                "UPDATE bulk_orders SET status = 'rejected', updated_at = now()"
                " WHERE id = :id AND status = 'pending_approval'"
            ),
            {"id": row.id},
        )
    else:
        return row
    return _row(db, row.id)


def _allocations(db: Session, order_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    if not order_ids:
        return []
    rows = db.execute(
        text(
            "SELECT a.id, a.bulk_order_id, a.project_id, a.store_id, a.site_name,"
            " a.project_line_id, a.quantity,"
            " coalesce((SELECT sum(c.quantity) FROM bulk_call_offs c"
            " WHERE c.allocation_id = a.id AND c.cancelled_at IS NULL), 0) AS called_off"
            " FROM bulk_allocations a WHERE a.bulk_order_id = ANY(CAST(:ids AS uuid[]))"
            " ORDER BY a.site_name, a.id"
        ),
        {"ids": [str(i) for i in order_ids]},
    ).mappings()
    return [dict(r) for r in rows]


def _call_offs(db: Session, order_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    if not order_ids:
        return []
    rows = db.execute(
        text(
            "SELECT c.id, c.number, c.bulk_order_id, c.allocation_id, c.project_id,"
            " c.quantity, c.required_by, c.department_id, c.remarks, c.value_paise,"
            " c.gst_paise, c.released_by, c.released_at, c.po_id, c.po_number,"
            " c.cancelled_at, c.requisition_id, a.site_name"
            " FROM bulk_call_offs c JOIN bulk_allocations a ON a.id = c.allocation_id"
            " WHERE c.bulk_order_id = ANY(CAST(:ids AS uuid[]))"
            " ORDER BY c.released_at DESC, c.number DESC"
        ),
        {"ids": [str(i) for i in order_ids]},
    ).mappings()
    return [dict(r) for r in rows]


def _status(row: Any, balance: Decimal) -> str:
    if row.status in ("closed", "pending_approval", "rejected"):
        return str(row.status)
    if balance <= 0:
        return "fully_released"
    if row.valid_till < today():
        return "expired"
    return "active"


def _allocation_view(a: dict[str, Any], codes: dict[str, str]) -> dict[str, Any]:
    qty, called = Decimal(a["quantity"]), Decimal(a["called_off"])
    return {
        "id": str(a["id"]),
        "project_id": str(a["project_id"]),
        "project_code": codes.get(str(a["project_id"]), ""),
        "store_id": str(a["store_id"]) if a["store_id"] else None,
        "site_name": a["site_name"],
        "project_line_id": str(a["project_line_id"]) if a["project_line_id"] else None,
        "allocated": _s(qty),
        "called_off": _s(called),
        "balance": _s(qty - called),
    }


def _call_off_view(c: dict[str, Any], codes: dict[str, str]) -> dict[str, Any]:
    return {
        "id": str(c["id"]),
        "number": c["number"],
        "bulk_order_id": str(c["bulk_order_id"]),
        "allocation_id": str(c["allocation_id"]),
        "project_id": str(c["project_id"]),
        "project_code": codes.get(str(c["project_id"]), ""),
        "site_name": c["site_name"],
        "quantity": _s(Decimal(c["quantity"])),
        "required_by": c["required_by"].isoformat(),
        "department_id": str(c["department_id"]) if c["department_id"] else None,
        "requisition_id": str(c["requisition_id"]) if c["requisition_id"] else None,
        "remarks": c["remarks"],
        "value_paise": c["value_paise"],
        "gst_paise": c["gst_paise"],
        "total_paise": c["value_paise"] + c["gst_paise"],
        "released_by": str(c["released_by"]),
        "released_at": c["released_at"].isoformat(),
        # The purchase order is issued by Purchase Orders from the call-off event; until
        # then it is None (not issued yet), never a made-up number.
        "po_id": str(c["po_id"]) if c["po_id"] else None,
        "po_number": c["po_number"],
        # Its order was cancelled, or could not be issued: the quantity is back with the site.
        "cancelled": c["cancelled_at"] is not None,
    }


class _Scope:
    """What one person may see: every bulk order and allocation for someone who sees every
    project (Procurement, CEO, Super Admin - the prototype's `procView`), else only the
    orders with an allocation on one of their projects, and only those allocations."""

    def __init__(self, db: Session, actor: Principal) -> None:
        self.all = sees_every_project(db, actor)
        projects = project_listing(db, actor)
        self.codes = {str(p.id): p.code for p in projects}

    def sees(self, project_id: Any) -> bool:
        return self.all or str(project_id) in self.codes


def _views(db: Session, actor: Principal, rows: list[Any]) -> list[dict[str, Any]]:
    scope = _Scope(db, actor)
    rows = [_sync(db, r) for r in rows]
    ids = [r.id for r in rows]
    allocs: dict[Any, list[dict[str, Any]]] = {}
    for a in _allocations(db, ids):
        allocs.setdefault(a["bulk_order_id"], []).append(a)
    calls: dict[Any, list[dict[str, Any]]] = {}
    for c in _call_offs(db, ids):
        calls.setdefault(c["bulk_order_id"], []).append(c)
    names = {
        str(k): v.name
        for k, v in party_refs(db, actor.org_id, list({r.vendor_org_id for r in rows})).items()
    }
    out = []
    for r in rows:
        mine = allocs.get(r.id, [])
        if not scope.all and not any(scope.sees(a["project_id"]) for a in mine):
            continue
        out.append(_view(r, mine, calls.get(r.id, []), names, scope))
    return out


def _view(
    r: Any,
    allocs: list[dict[str, Any]],
    calls: list[dict[str, Any]],
    names: dict[str, str],
    scope: _Scope,
) -> dict[str, Any]:
    qty, closed = Decimal(r.quantity), Decimal(r.closed_qty)
    live = [c for c in calls if c["cancelled_at"] is None]
    called = sum((Decimal(c["quantity"]) for c in live), Decimal(0))
    assigned = sum((Decimal(a["quantity"]) for a in allocs), Decimal(0))
    balance = qty - called - closed
    status = _status(r, balance)
    landed_rate = r.rate_paise + r.freight_per_unit_paise
    value = _money(qty, landed_rate)
    return {
        "id": str(r.id),
        "number": r.number,
        "item_id": str(r.item_id),
        "item_code": r.item_code,
        "description": r.description,
        "uom": r.uom,
        "vendor_org_id": str(r.vendor_org_id),
        "vendor_name": names.get(str(r.vendor_org_id), ""),
        "quantity": _s(qty),
        "rate_paise": r.rate_paise,
        "reference_rate_paise": r.reference_rate_paise,
        # prototype "-x% vs CAPEX": the bulk rate against the CAPEX rate of the material on
        # the reference project; None without one.
        "discount_bp": None
        if not r.reference_rate_paise
        else int(
            (
                Decimal(r.reference_rate_paise - r.rate_paise) * 10000 / r.reference_rate_paise
            ).to_integral_value(rounding=ROUND_HALF_UP)
        ),
        "saving_paise": None
        if not r.reference_rate_paise
        else _money(qty, r.reference_rate_paise - r.rate_paise),
        "gst_bp": r.gst_bp,
        "freight_per_unit_paise": r.freight_per_unit_paise,
        # prototype "Bulk commitment": quantity x bulk rate (ex-GST, ex-freight)
        "commitment_paise": _money(qty, r.rate_paise),
        "value_paise": value,  # with freight to site, ex-GST: what the approval weighs
        "advance_bp": r.advance_bp,
        "credit_days": r.credit_days,
        "payment_terms": payment_terms(r.advance_bp, r.credit_days),
        "valid_till": r.valid_till.isoformat(),
        "call_off_notice_days": r.call_off_notice_days,
        "min_call_off_qty": _s(Decimal(r.min_call_off_qty)),
        "terms": r.terms,
        "status": status,
        "approval_request_id": str(r.approval_request_id) if r.approval_request_id else None,
        "called_off": _s(called),
        "called_off_value_paise": sum(c["value_paise"] for c in live),
        "closed_qty": _s(closed),
        "close_reason": r.close_reason,
        "balance": _s(balance),
        "released_pct": float((called / qty * 100).quantize(Decimal("0.1"))),
        "assigned": _s(assigned),
        "pool": _s(qty - closed - assigned),  # prototype "unassigned pool"
        "can_call_off": status == "active",
        "allocations": [
            _allocation_view(a, scope.codes) for a in allocs if scope.sees(a["project_id"])
        ],
        "call_offs": [_call_off_view(c, scope.codes) for c in calls if scope.sees(c["project_id"])],
        # The RFQ it was awarded on; None for a direct order with a known vendor.
        "rfq_id": str(r.rfq_id) if r.rfq_id else None,
        "rfq_number": r.rfq_number,
        "created_by": str(r.created_by),
        "created_at": r.created_at.isoformat(),
    }


def listing(
    db: Session,
    actor: Principal,
    *,
    tab: str = "all",
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """The "Active" tab (active or awaiting approval) or "All bulk orders", newest first;
    with a project, the ones it has a share in."""
    rows = db.execute(
        text(f"SELECT {ORDER_COLUMNS} FROM bulk_orders ORDER BY created_at DESC, number DESC")  # noqa: S608
    ).all()
    views = _views(db, actor, list(rows))
    if project_id is not None:
        wanted = str(project_id)
        views = [v for v in views if any(a["project_id"] == wanted for a in v["allocations"])]
    if tab == "active":
        views = [v for v in views if v["status"] in ("active", "pending_approval")]
    return views


def detail(db: Session, actor: Principal, order_id: uuid.UUID) -> dict[str, Any]:
    views = _views(db, actor, [_row(db, order_id)])
    if not views:
        raise NotAvailable()
    return views[0]


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The four boxes: active (with how many await approval), bulk commitment, called off by
    sites (and its share of the commitment), volume-discount saving against CAPEX."""
    views = listing(db, actor, project_id=project_id)
    commitment = sum(v["commitment_paise"] for v in views)
    called = sum(v["called_off_value_paise"] for v in views)
    savings = [v["saving_paise"] for v in views if v["saving_paise"] is not None]
    return {
        "active": sum(1 for v in views if v["status"] in ("active", "pending_approval")),
        "awaiting_approval": sum(1 for v in views if v["status"] == "pending_approval"),
        "commitment_paise": commitment,
        "called_off_paise": called,
        "called_off_pct": round(called * 100 / commitment) if commitment else None,
        "saving_paise": sum(savings) if savings else None,
        "total": len(views),
    }


def _billing_rows(db: Session, actor: Principal, views: list[dict[str, Any]]) -> Any:
    """Prototype `Calc.bulkBilling`: per site, the quantity taken is its bill. Billable is
    the call-offs' value with freight and GST; invoiced and paid are what the vendor billed
    on the call-off POs; the unbilled balance (never payable) is what the site has not taken,
    at the bulk rate with freight and GST."""
    po_ids = sorted({c["po_id"] for v in views for c in v["call_offs"] if c["po_id"]})
    billed = None
    if _invoices is not None:
        billed = _invoices(db, actor.org_id, po_ids)
    rows = []
    for v in views:
        unit = v["rate_paise"] + v["freight_per_unit_paise"]
        for a in v["allocations"]:
            calls = [
                c for c in v["call_offs"] if c["allocation_id"] == a["id"] and not c["cancelled"]
            ]
            bill = sum(c["total_paise"] for c in calls)
            invoiced = paid = None
            if billed is not None:
                got = [billed.get(c["po_id"], {}) for c in calls if c["po_id"]]
                invoiced = sum(g.get("invoiced_paise", 0) for g in got)
                paid = sum(g.get("paid_paise", 0) for g in got)
            balance = Decimal(a["balance"])
            unbilled = _money(balance, unit)
            rows.append(
                {
                    "bulk_order_id": v["id"],
                    "bulk_order_number": v["number"],
                    "vendor_name": v["vendor_name"],
                    "description": v["description"],
                    "uom": v["uom"],
                    "allocation_id": a["id"],
                    "site_name": a["site_name"],
                    "project_id": a["project_id"],
                    "project_code": a["project_code"],
                    "allocated": a["allocated"],
                    "taken": a["called_off"],
                    "billable_paise": bill,
                    "invoiced_paise": invoiced,
                    "paid_paise": paid,
                    "not_yet_invoiced_paise": None if invoiced is None else bill - invoiced,
                    "unbilled_balance_paise": unbilled + _gst(unbilled, v["gst_bp"]),
                }
            )
    return rows, billed is not None


def billing(db: Session, actor: Principal, *, order_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The "Billing by site" tab, or one order's billing panel."""
    views = [detail(db, actor, order_id)] if order_id else listing(db, actor)
    rows, known = _billing_rows(db, actor, views)
    return {
        "rows": rows,
        "not_available": []
        if known
        else ["invoiced, paid, not yet invoiced: purchase invoices are not part of this licence"],
    }


def utilisation(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Analytics & Reports' "Bulk order utilisation report" (prototype): one row per site,
    plus the unassigned pool for someone who sees every project."""
    rows = []
    every = sees_every_project(db, actor)
    for v in listing(db, actor):
        common = {
            "bulk_order_number": v["number"],
            "item": v["item_code"],
            "vendor": v["vendor_name"],
            "rate_paise": v["rate_paise"],
            "discount_bp": v["discount_bp"],
            "status": v["status"],
        }
        for a in v["allocations"]:
            rows.append(
                {
                    **common,
                    "project_id": a["project_id"],
                    "site": a["site_name"],
                    "allocated": a["allocated"],
                    "called_off": a["called_off"],
                    "balance": a["balance"],
                }
            )
        if every and Decimal(v["pool"]) > 0:
            rows.append(
                {
                    **common,
                    "project_id": None,
                    "site": "(unassigned pool)",
                    "allocated": v["pool"],
                    "called_off": "0.000",
                    "balance": v["pool"],
                }
            )
    return rows


def site_in_use(db: Session, store_id: uuid.UUID) -> str | None:
    """BR-007 for Inventory: why a site or store may not be switched off, or None. A site
    holding quantity not yet called off on a bulk order still open (not closed, rejected or
    fully released) keeps it; move that quantity or close the balance first."""
    row = db.execute(
        text(
            "SELECT o.number, a.quantity - coalesce((SELECT sum(c.quantity) FROM bulk_call_offs c"
            " WHERE c.allocation_id = a.id AND c.cancelled_at IS NULL), 0) AS left_qty"
            " FROM bulk_allocations a JOIN bulk_orders o ON o.id = a.bulk_order_id"
            " WHERE a.store_id = :s AND o.status IN ('pending_approval', 'active')"
            " AND o.quantity - o.closed_qty > (SELECT coalesce(sum(c.quantity), 0)"
            " FROM bulk_call_offs c WHERE c.bulk_order_id = o.id AND c.cancelled_at IS NULL)"
            " ORDER BY o.number LIMIT 1"
        ),
        {"s": store_id},
    ).one_or_none()
    if row is None or Decimal(row.left_qty) <= 0:
        return None
    return (
        f"this site still holds {_s(Decimal(row.left_qty))} on bulk order {row.number};"
        " move that quantity to another site or close the bulk order's balance first (BR-007)"
    )


def call_off_listing(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """The "Call-off POs" tab: every call-off the person may see, newest first."""
    out = []
    for v in listing(db, actor):
        for c in v["call_offs"]:
            out.append(
                {
                    **c,
                    "bulk_order_number": v["number"],
                    "item_code": v["item_code"],
                    "description": v["description"],
                    "uom": v["uom"],
                    "vendor_name": v["vendor_name"],
                }
            )
    out.sort(key=lambda c: c["released_at"], reverse=True)
    return out


# -- sites -------------------------------------------------------------------------------------


def sites(db: Session, actor: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """Where a project can receive a bulk order: its active sites and stores, or the project
    itself when sites are not available."""
    project = get_project(db, project_id)
    if project is None or not visible(db, actor, project_id):
        raise NotAvailable()
    found = _sites(db, actor.org_id, project_id) if _sites is not None else None
    if found is None:
        return [{"store_id": None, "site_name": project.name, "kind": "project"}]
    return [
        {"store_id": str(s["id"]), "site_name": s["name"], "kind": s["kind"]}
        for s in found
        if s.get("active", True)
    ]


def _site(db: Session, actor: Principal, project_id: uuid.UUID, store_id: Any) -> dict[str, Any]:
    options = sites(db, actor, project_id)
    if options[0]["store_id"] is None:
        if store_id is not None:
            raise InvalidBulkOrder("this project has no sites to choose from")
        return options[0]
    for s in options:
        if s["store_id"] == (str(store_id) if store_id else None):
            return s
    raise InvalidBulkOrder("choose one of the project's active sites or stores")


def _line_of(db: Session, actor: Principal, project_id: uuid.UUID, item_id: uuid.UUID) -> Any:
    for line in project_items(db, actor, project_id):
        if line["item_id"] == str(item_id):
            return line
    return None


def before_ordering(
    db: Session, actor: Principal, item_id: uuid.UUID, reference_project_id: uuid.UUID | None
) -> dict[str, Any]:
    """What to know while a bulk order is being written: the value above which it needs an
    approval, and the project's own rate, which the saving is measured against."""
    line = None
    if reference_project_id is not None:
        if not visible(db, actor, reference_project_id):
            raise NotAvailable()
        line = _line_of(db, actor, reference_project_id, item_id)
    return {
        "approval_above_paise": workflow.bulk_limit(db, actor.org_id),
        "normal_rate_paise": line.get("capex_rate_paise") if line else None,
    }


# -- placing ------------------------------------------------------------------------------------


def _check_allocations(
    db: Session, actor: Principal, item_id: uuid.UUID, allocations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if len(allocations) > MAX_ALLOCATIONS:
        raise InvalidBulkOrder(f"at most {MAX_ALLOCATIONS} site allocations")
    out, seen = [], set()
    for a in allocations:
        project_id = uuid.UUID(str(a["project_id"]))
        site = _site(db, actor, project_id, a.get("store_id"))
        key = (project_id, site["site_name"])
        if key in seen:
            raise InvalidBulkOrder(f"{site['site_name']} is allocated twice")
        seen.add(key)
        line = _line_of(db, actor, project_id, item_id)
        if line is None:
            # prototype: only projects that have this material can be allocated
            raise InvalidBulkOrder("the project has no line for this material in Material Master")
        out.append(
            {
                "project_id": project_id,
                "store_id": site["store_id"],
                "site_name": site["site_name"],
                "project_line_id": line["id"],
                "quantity": _qty(a["quantity"]),
            }
        )
    return out


def _approved_left(db: Session, project_line_id: Any) -> Decimal | None:
    """What is still free of a project's approved quantity. A call-off counts from the
    moment it is made; Material Master hears of it only when its order is issued."""
    left = approved_left(db, uuid.UUID(str(project_line_id)))
    if left is None:
        return None
    waiting = db.scalar(
        text(
            "SELECT coalesce(sum(c.quantity), 0) FROM bulk_call_offs c"
            " JOIN bulk_allocations a ON a.id = c.allocation_id"
            " WHERE a.project_line_id = :l AND c.po_id IS NULL AND c.cancelled_at IS NULL"
        ),
        {"l": project_line_id},
    )
    return max(Decimal(0), left - Decimal(waiting or 0))


def _check_approved(
    db: Session, wanted: list[dict[str, Any]], current: list[dict[str, Any]]
) -> None:
    """A project is never given more than is still free of its approved quantity. What its
    sites already called off on this order is ordered, so it is not counted twice."""
    need: dict[str, Decimal] = {}
    names: dict[str, str] = {}
    for a in wanted:
        key = str(a["project_line_id"])
        need[key] = need.get(key, Decimal(0)) + a["quantity"]
        names[key] = a["site_name"]
    for a in current:
        key = str(a["project_line_id"])
        if key in need:
            need[key] -= Decimal(a["called_off"])
    for key, qty in need.items():
        if qty <= 0:
            continue
        left = _approved_left(db, key)
        if left is not None and qty > left:
            raise InvalidBulkOrder(
                f"{names[key]}: only {_s(left)} of the project's approved quantity is still free"
            )


def check_contract(db: Session, actor: Principal, fields: dict[str, Any]) -> dict[str, Any]:
    """The rules every bulk contract meets, whoever its vendor turns out to be: the material,
    the quantity, how long it holds, and its site allocations. Returned ready to store."""
    item_id = uuid.UUID(str(fields["item_id"]))
    try:
        item = get_item(db, item_id)
    except LookupError as exc:
        raise InvalidBulkOrder("material not found in Material Master") from exc
    if item["status"] != "active":
        raise InvalidBulkOrder("the material is not active in Material Master")
    qty = _qty(fields["quantity"])
    if qty <= 0:
        raise InvalidBulkOrder("enter the total quantity")
    valid_till: date = fields["valid_till"]
    if valid_till <= today():
        raise InvalidBulkOrder("the valid-till date must be in the future")
    min_call = _qty(fields.get("min_call_off_qty") or 1, "minimum call-off")
    if min_call <= 0:
        raise InvalidBulkOrder("the minimum call-off must be above zero")
    reference_project = fields.get("reference_project_id")
    line = None
    if reference_project is not None:
        if not visible(db, actor, reference_project):
            raise NotAvailable()
        line = _line_of(db, actor, reference_project, item_id)
        if line is None:
            raise InvalidBulkOrder("the reference project has no line for this material")
    allocations = _check_allocations(db, actor, item_id, fields.get("allocations") or [])
    if sum((a["quantity"] for a in allocations), Decimal(0)) > qty:
        raise InvalidBulkOrder("the site allocations exceed the bulk quantity")
    _check_approved(db, allocations, [])
    return {
        "item_id": item_id,
        "item_code": item["item_code"],
        "description": item["description"],
        "uom": item["uom"],
        "reference_project_id": reference_project,
        "reference_rate_paise": line.get("capex_rate_paise") if line else None,
        "project_line_id": line["id"] if line else None,
        "quantity": qty,
        "valid_till": valid_till,
        "call_off_notice_days": int(fields.get("call_off_notice_days") or 0),
        "min_call_off_qty": min_call,
        "terms": fields.get("terms"),
        "allocations": allocations,
    }


def insert_order(
    db: Session, actor: Principal, contract: dict[str, Any], terms: dict[str, Any], *, status: str
) -> tuple[uuid.UUID, str]:
    """Write one bulk order: a checked contract, and the vendor and money agreed for it."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"bpo:{actor.org_id}"})
    year = today().year
    seq = 1 + int(
        db.scalar(
            text("SELECT count(*) FROM bulk_orders WHERE number LIKE :p"), {"p": f"BPO-{year}-%"}
        )
        or 0
    )
    order_id = uuid.uuid4()
    number = f"BPO-{year}-{seq:04d}"
    db.execute(
        text(
            "INSERT INTO bulk_orders (id, org_id, number, item_id, item_code, description, uom,"
            " reference_project_id, vendor_org_id, quantity, rate_paise, reference_rate_paise,"
            " gst_bp, freight_per_unit_paise, advance_bp, credit_days, valid_till,"
            " call_off_notice_days, min_call_off_qty, terms, status, approved_at, created_by,"
            " rfq_id, rfq_number, award_approval_id)"
            " VALUES (:id, :o, :no, :item, :code, :desc, :uom, :refp, :v, :q, :rate, :ref, :gst,"
            " :fr, :adv, :cr, :vt, :notice, :minq, :terms, :st,"
            " CASE WHEN CAST(:st AS varchar) = 'active' THEN now() END, :u,"
            " :rfq, :rfq_no, :award)"
        ),
        {
            "id": order_id,
            "o": actor.org_id,
            "no": number,
            "item": contract["item_id"],
            "code": contract["item_code"],
            "desc": contract["description"],
            "uom": contract["uom"],
            "refp": contract["reference_project_id"],
            "v": terms["vendor_org_id"],
            "q": contract["quantity"],
            "rate": terms["rate_paise"],
            "ref": contract["reference_rate_paise"],
            "gst": terms["gst_bp"],
            "fr": terms["freight_per_unit_paise"],
            "adv": terms["advance_bp"],
            "cr": terms["credit_days"],
            "vt": contract["valid_till"],
            "notice": contract["call_off_notice_days"],
            "minq": contract["min_call_off_qty"],
            "terms": contract["terms"],
            "st": status,
            "u": actor.user_id,
            "rfq": terms.get("rfq_id"),
            "rfq_no": terms.get("rfq_number"),
            "award": terms.get("award_approval_id"),
        },
    )
    _store_allocations(db, actor, order_id, contract["allocations"])
    return order_id, number


def create(db: Session, actor: Principal, fields: dict[str, Any]) -> dict[str, Any]:
    """ "Direct bulk order (known vendor)": place it, with its site allocations."""
    vendor_org_id = uuid.UUID(str(fields["vendor_org_id"]))
    ref = party_refs(db, actor.org_id, [vendor_org_id]).get(vendor_org_id)
    if ref is None or ref.status != "approved":
        raise Conflict("bulk orders can be placed only with vendors your company has approved")
    contract = check_contract(db, actor, fields)
    qty = contract["quantity"]
    rate, freight = int(fields["rate_paise"]), int(fields.get("freight_per_unit_paise") or 0)
    value = _money(qty, rate + freight)
    limit = workflow.bulk_limit(db, actor.org_id)
    needs_approval = limit is not None and value > limit
    order_id, number = insert_order(
        db,
        actor,
        contract,
        {
            "vendor_org_id": vendor_org_id,
            "rate_paise": rate,
            "gst_bp": int(fields["gst_bp"]),
            "freight_per_unit_paise": freight,
            "advance_bp": int(fields.get("advance_bp") or 0),
            "credit_days": int(fields.get("credit_days") or 0),
        },
        status="pending_approval" if needs_approval else "active",
    )
    if needs_approval:
        req = workflow.start(
            db,
            actor,
            ladder="order",
            owner_module=MODULE,
            subject_type="bulk_order",
            subject_id=str(order_id),
            amount_paise=value,
            project_id=contract["reference_project_id"],
            title=f"{number} bulk order {contract['description']} - {ref.name}",
        )
        db.execute(
            text("UPDATE bulk_orders SET approval_request_id = :r WHERE id = :id"),
            {"r": req["id"], "id": order_id},
        )
    _audit(
        db,
        actor,
        "order_placed",
        "bulk_order",
        order_id,
        number=number,
        vendor=ref.name,
        quantity=qty,
        rate_paise=rate,
        sites=len(contract["allocations"]),
        approval="needed" if needs_approval else "below limit",
    )
    return detail(db, actor, order_id)


def _store_allocations(
    db: Session, actor: Principal, order_id: uuid.UUID, allocations: list[dict[str, Any]]
) -> None:
    for a in allocations:
        db.execute(
            text(
                "INSERT INTO bulk_allocations (id, org_id, bulk_order_id, project_id, store_id,"
                " site_name, project_line_id, quantity, updated_by)"
                " VALUES (:id, :o, :b, :p, :s, :n, :l, :q, :u)"
            ),
            {
                "id": uuid.uuid4(),
                "o": actor.org_id,
                "b": order_id,
                "p": a["project_id"],
                "s": a["store_id"],
                "n": a["site_name"],
                "l": a["project_line_id"],
                "q": a["quantity"],
                "u": actor.user_id,
            },
        )


# -- allocating ---------------------------------------------------------------------------------


def allocate(
    db: Session, actor: Principal, order_id: uuid.UUID, allocations: list[dict[str, Any]]
) -> dict[str, Any]:
    """ "Assign / change site quantities": the whole allocation, as the prototype saves it.
    A site's quantity never goes below what it has called off (a site with call-offs cannot
    be removed, BR-007), and the total never above the order less the closed balance."""
    row = _sync(db, _row(db, order_id, lock=True))
    current = {(str(a["project_id"]), a["site_name"]): a for a in _allocations(db, [row.id])}
    status = _status(row, Decimal(1))  # the balance does not matter for these states
    if status in ("closed", "rejected"):
        raise Conflict(f"the bulk order is {status}")
    wanted = _check_allocations(db, actor, row.item_id, allocations)
    total = sum((a["quantity"] for a in wanted), Decimal(0))
    if total > Decimal(row.quantity) - Decimal(row.closed_qty):
        raise InvalidBulkOrder("the site allocations exceed the bulk quantity")  # BR-407
    _check_approved(db, wanted, list(current.values()))
    keep = set()
    for a in wanted:
        key = (str(a["project_id"]), a["site_name"])
        old = current.get(key)
        if old is None:
            _store_allocations(db, actor, row.id, [a])
            continue
        keep.add(key)
        if a["quantity"] < Decimal(old["called_off"]):
            raise InvalidBulkOrder(
                f"{a['site_name']}: cannot go below the {_s(Decimal(old['called_off']))}"
                " already called off"
            )
        db.execute(
            text(
                "UPDATE bulk_allocations SET quantity = :q, updated_by = :u, updated_at = now()"
                " WHERE id = :id"
            ),
            {"q": a["quantity"], "u": actor.user_id, "id": old["id"]},
        )
    for key, old in current.items():
        if key in keep:
            continue
        if Decimal(old["called_off"]) > 0:
            # BR-007: a site with call-offs stays (its quantity can only go down to them)
            raise InvalidBulkOrder(
                f"{old['site_name']} has call-offs and cannot be removed from the order"
            )
        db.execute(text("DELETE FROM bulk_allocations WHERE id = :id"), {"id": old["id"]})
    _audit(db, actor, "allocation_changed", "bulk_order", row.id, sites=len(wanted), assigned=total)
    return detail(db, actor, row.id)


# -- calling off --------------------------------------------------------------------------------


def call_off(
    db: Session,
    actor: Principal,
    order_id: uuid.UUID,
    allocation_id: uuid.UUID,
    fields: dict[str, Any],
) -> dict[str, Any]:
    """ "Send call-off to vendor": part of a site's allocation, at the bulk rate."""
    row = _sync(db, _row(db, order_id, lock=True))
    allocs = {str(a["id"]): a for a in _allocations(db, [row.id])}
    alloc = allocs.get(str(allocation_id))
    if alloc is None or not visible(db, actor, alloc["project_id"]):
        raise NotAvailable()
    called_total = sum((Decimal(a["called_off"]) for a in allocs.values()), Decimal(0))
    status = _status(row, Decimal(row.quantity) - called_total - Decimal(row.closed_qty))
    if status != "active":
        raise Conflict(f"call-offs are not possible: the bulk order is {status.replace('_', ' ')}")
    balance = Decimal(alloc["quantity"]) - Decimal(alloc["called_off"])
    qty = _qty(fields["quantity"])
    if qty <= 0 or qty > balance:
        # BR-407: never more than the site's allocation
        raise InvalidBulkOrder(f"enter a quantity within the site balance of {_s(balance)}")
    minimum = min(Decimal(row.min_call_off_qty), balance)
    if qty < minimum:
        raise InvalidBulkOrder(f"the minimum call-off is {_s(minimum)}")
    required_by: date = fields["required_by"]
    earliest = today() + timedelta(days=row.call_off_notice_days)
    if required_by < earliest:
        raise InvalidBulkOrder(
            f"the vendor needs {row.call_off_notice_days} days' notice: need-by no sooner than"
            f" {earliest.isoformat()}"
        )
    department_id = fields.get("department_id")
    if department_id is not None:
        dept = get_department(db, department_id)
        if dept is None or str(dept.project_id) != str(alloc["project_id"]):
            raise InvalidBulkOrder("the department is not on this project")

    ref = party_refs(db, actor.org_id, [row.vendor_org_id]).get(row.vendor_org_id)
    if ref is None or ref.status != "approved":
        # Founder, PO-3: nothing may be issued to a vendor who is not approved.
        raise Conflict("the vendor is not approved by your company at the moment")
    if alloc["project_line_id"]:
        left = _approved_left(db, alloc["project_line_id"])
        if left is not None and qty > left:
            raise InvalidBulkOrder(
                f"only {_s(left)} {row.uom} of this project's approved quantity is still free"
            )

    requisition_id = fields.get("requisition_id")
    if requisition_id is not None:
        _check_requisition(db, actor, requisition_id, row, alloc["project_id"])

    value = _money(qty, row.rate_paise + row.freight_per_unit_paise)
    gst = _gst(value, row.gst_bp)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"bco:{actor.org_id}"})
    year = today().year
    seq = 1 + int(
        db.scalar(
            text("SELECT count(*) FROM bulk_call_offs WHERE number LIKE :p"),
            {"p": f"CO-{year}-%"},
        )
        or 0
    )
    call_id, number = uuid.uuid4(), f"CO-{year}-{seq:04d}"
    db.execute(
        text(
            "INSERT INTO bulk_call_offs (id, org_id, number, bulk_order_id, allocation_id,"
            " project_id, quantity, required_by, department_id, remarks, value_paise, gst_paise,"
            " requisition_id, released_by)"
            " VALUES (:id, :o, :no, :b, :a, :p, :q, :rb, :d, :rm, :v, :g, :req, :u)"
        ),
        {
            "id": call_id,
            "o": actor.org_id,
            "no": number,
            "b": row.id,
            "a": alloc["id"],
            "p": alloc["project_id"],
            "q": qty,
            "rb": required_by,
            "d": department_id,
            "rm": fields.get("remarks"),
            "v": value,
            "g": gst,
            "req": requisition_id,
            "u": actor.user_id,
        },
    )
    # Purchase Orders issues the order at the bulk rate from this event (contract with Ayush's
    # `purchase_orders`; see bulk-orders.md). Everything the order needs is here, so it never
    # has to read this module's tables.
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="bulk_orders.call_off_released",
        version=1,
        payload={
            "call_off_id": str(call_id),
            "call_off_number": number,
            "bulk_order_id": str(row.id),
            "bulk_order_number": row.number,
            "vendor_org_id": str(row.vendor_org_id),
            "project_id": str(alloc["project_id"]),
            "project_line_id": str(alloc["project_line_id"]) if alloc["project_line_id"] else None,
            "department_id": str(department_id) if department_id else None,
            "item_id": str(row.item_id),
            "item_code": row.item_code,
            "description": row.description,
            "uom": row.uom,
            "quantity": _s(qty),
            "rate_paise": row.rate_paise,
            "freight_paise": _money(qty, row.freight_per_unit_paise),
            "gst_bp": row.gst_bp,
            "advance_bp": row.advance_bp,
            "credit_days": row.credit_days,
            "required_by": required_by.isoformat(),
            "site_name": alloc["site_name"],
            "store_id": str(alloc["store_id"]) if alloc["store_id"] else None,
            "terms": f"CALL-OFF against bulk order {row.number} - deliver to site:"
            f" {alloc['site_name']}. Bulk terms apply: {row.terms or '-'}",
            "released_by": str(actor.user_id),
        },
    )
    _audit(
        db,
        actor,
        "call_off_released",
        "bulk_order",
        row.id,
        call_off=number,
        site=alloc["site_name"],
        quantity=qty,
        value_paise=value,
    )
    view = detail(db, actor, row.id)
    view["call_off"] = next(c for c in view["call_offs"] if c["id"] == str(call_id))
    return view


def _check_requisition(
    db: Session, actor: Principal, requisition_id: uuid.UUID, row: Any, project_id: Any
) -> None:
    waiting = _waiting(db, actor) if _waiting is not None else []
    found = next((r for r in waiting if r["id"] == str(requisition_id)), None)
    if found is None:
        raise InvalidBulkOrder("that requisition is not waiting to be bought")
    if found["project_id"] != str(project_id) or found["item_id"] != str(row.item_id):
        raise InvalidBulkOrder("that requisition asks for something else, or for another project")


def called_off(db: Session, requisition_ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID | None]:
    """Which of these requisitions a live call-off answers, and its purchase order (None
    until the order is issued)."""
    if not requisition_ids:
        return {}
    rows = db.execute(
        text(
            "SELECT requisition_id, po_id FROM bulk_call_offs WHERE cancelled_at IS NULL"
            " AND requisition_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": [str(i) for i in requisition_ids]},
    )
    return {r.requisition_id: r.po_id for r in rows}


def link_purchase_order(
    db: Session, call_off_id: uuid.UUID, po_id: uuid.UUID, po_number: str
) -> None:
    """Purchase Orders reports the order it issued for a call-off (relay handler)."""
    db.execute(
        text(
            "UPDATE bulk_call_offs SET po_id = :po, po_number = :no"
            " WHERE id = :id AND po_id IS NULL"
        ),
        {"po": po_id, "no": po_number, "id": call_off_id},
    )


def cancel_call_off(db: Session, call_off_id: uuid.UUID) -> None:
    """Its order was cancelled, or could not be issued (relay handler): the quantity goes
    back to the site's balance."""
    db.execute(
        text(
            "UPDATE bulk_call_offs SET cancelled_at = now() WHERE id = :id AND cancelled_at IS NULL"
        ),
        {"id": call_off_id},
    )


# -- closing ------------------------------------------------------------------------------------


def close(db: Session, actor: Principal, order_id: uuid.UUID, *, reason: str) -> dict[str, Any]:
    """ "Close remaining balance": the unreleased quantity is cancelled; call-offs already
    made are not touched."""
    row = _sync(db, _row(db, order_id, lock=True))
    view = detail(db, actor, row.id)
    balance = Decimal(view["balance"])
    if view["status"] not in ("active", "expired") or balance <= 0:
        raise Conflict("only an active or expired bulk order with a balance can be closed")
    db.execute(
        text(
            "UPDATE bulk_orders SET status = 'closed', closed_qty = :q, close_reason = :r,"
            " closed_by = :u, closed_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"q": balance, "r": reason.strip(), "u": actor.user_id, "id": row.id},
    )
    _audit(db, actor, "balance_closed", "bulk_order", row.id, quantity=balance, reason=reason)
    return detail(db, actor, row.id)
