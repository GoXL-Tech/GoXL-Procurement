"""Receive Material (prototype screen "receiving", screen 19): challans and goods receipts.

The flow, as the prototype runs it:

1. **Expected deliveries.** Live purchase orders (issued or acknowledged) with quantity
   still to come. Overdue when the delivery date has passed.
2. **Upload challan.** The vendor's delivery note: number, date, quantity as per challan,
   vehicle, LR / docket number, receiving store, photo or PDF, remarks. The quantity may not
   exceed what is still pending. A challan number already recorded for the same PO is
   refused (BR-403).
3. **Record GRN** against one challan: quantity received, rejected, quality inspection,
   received-on date, remarks. Accepted = received - rejected. Stock goes up by the accepted
   quantity at the challan's store, exactly once (BR-405), and the material's received
   quantity on the project is recorded. `receiving.grn_recorded` is published for the
   three-way match and the purchase order's received figure.
4. **Confirm receipt.** The engineering in-charge (Project Manager, Engineer-in-charge,
   Engineering Head) confirms the GRN.

Who sees what: store roles only their own stores (BR-404) and the orders of those stores'
projects; everyone else the orders of the projects they may see. Orders are read through
the purchase orders' public interface as the company itself (no person), then narrowed
here, because a Store In-charge is usually not on the project team.

Pending = ordered - accepted (the prototype's `Calc.grnQty`): rejected material is still
owed by the vendor. Over-receipt tolerance is a missing rule (business-rules.md), so
nothing above the pending quantity is accepted.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.principal import OrgKind, Principal
from app.modules.inventory.public import receive, store_limited, stores_of, visible_store_ids
from app.modules.materials.public import get_item, record_quantity
from app.modules.purchase_orders.public import listing as po_listing
from app.modules.purchase_orders.public import po_lines
from app.modules.receiving import routing
from app.modules.vendors.public import party_refs
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, store
from app.platform.documents.public import get as get_document
from app.platform.projects.public import get as get_project
from app.platform.projects.public import visible

MODULE = "receiving"
CAPABILITY = "receiving.core"
VIEW, RECORD, CONFIRM = "receiving.view", "receiving.record", "receiving.confirm"
IST = ZoneInfo("Asia/Kolkata")
OPEN = ("issued", "acknowledged")
QUALITY = ("passed", "passed_with_remarks", "rejected")
PO_VIEW_ALL = "purchase_orders.view_all"
QTY = Decimal("0.001")


class InvalidReceipt(ValueError):
    """The challan or GRN cannot be recorded as entered (422)."""


def today() -> date:
    return datetime.now(IST).date()


def _require(actor: Principal, *perms: str) -> None:
    if actor.org_kind is not OrgKind.BUYER:
        raise NotAvailable()
    if not any(p in actor.permissions for p in perms):
        raise Forbidden("you do not have the right for this")


def _qty(value: Any, what: str) -> Decimal:
    try:
        q = Decimal(str(value)).quantize(QTY)
    except (InvalidOperation, ValueError) as exc:
        raise InvalidReceipt(f"{what} is not a number") from exc
    if q < 0:
        raise InvalidReceipt(f"{what} cannot be negative")
    return q


def _clean(value: str | None, limit: int) -> str | None:
    v = (value or "").strip()
    return v[:limit] or None


# -- the orders, read as the company ----------------------------------------------------------


def _company(org_id: uuid.UUID) -> Principal:
    """The company itself reading its own orders: no person, every project."""
    return Principal(
        user_id=uuid.UUID(int=0),
        org_id=org_id,
        org_kind=OrgKind.BUYER,
        permissions=frozenset({PO_VIEW_ALL}),
    )


def _orders(db: Session, org_id: uuid.UUID) -> list[dict[str, Any]]:
    return po_listing(db, _company(org_id), tab="all")


def _order(db: Session, org_id: uuid.UUID, po_id: uuid.UUID) -> dict[str, Any]:
    order = next((o for o in _orders(db, org_id) if o["id"] == str(po_id)), None)
    if order is None:
        raise NotAvailable()
    return order


def _accepted(db: Session, po_ids: list[str] | None = None) -> dict[tuple[str, int], Decimal]:
    rows = db.execute(
        text(
            "SELECT po_id, line_ref, sum(qty_accepted) AS q FROM receiving_grns"
            " WHERE (CAST(:ids AS uuid[]) IS NULL OR po_id = ANY (CAST(:ids AS uuid[])))"
            " GROUP BY po_id, line_ref"
        ),
        {"ids": po_ids},
    ).all()
    return {(str(r.po_id), r.line_ref): Decimal(r.q) for r in rows}


class _Scope:
    """What this person may see and act for."""

    def __init__(self, db: Session, actor: Principal) -> None:
        self.db, self.actor = db, actor
        self.limited = store_limited(db, actor)
        self.store_ids = visible_store_ids(db, actor)  # None: every store
        self._stores: dict[uuid.UUID, list[Any]] = {}

    def stores(self, project_id: uuid.UUID) -> list[Any]:
        """The active stores of the project this person may receive into."""
        if project_id not in self._stores:
            self._stores[project_id] = [
                s
                for s in stores_of(self.db, project_id)
                if s.active and (self.store_ids is None or s.id in self.store_ids)
            ]
        return self._stores[project_id]

    def project(self, project_id: uuid.UUID) -> bool:
        if self.limited:
            return bool(self.stores(project_id))
        return visible(self.db, self.actor, project_id)

    def store(self, store_id: uuid.UUID) -> bool:
        return self.store_ids is None or store_id in self.store_ids


# What a store can take in. A small-store item is in no catalogue, so it is received and
# billed like any other delivery but moves no stock. Work is received by a Service GRN.
GOODS = ("material", "small_store")


def _material_lines(db: Session, po_id: str) -> list[dict[str, Any]]:
    return [x for x in po_lines(db, uuid.UUID(po_id)) if x["item_kind"] in GOODS]


def _names(db: Session, org_id: uuid.UUID, vendor_ids: set[str]) -> dict[str, str]:
    refs = party_refs(db, org_id, [uuid.UUID(v) for v in vendor_ids]) if vendor_ids else {}
    return {str(k): v.name for k, v in refs.items()}


def _codes(db: Session, project_ids: set[str]) -> dict[str, str]:
    out = {}
    for p in project_ids:
        info = get_project(db, uuid.UUID(p))
        out[p] = info.code if info else ""
    return out


# -- expected deliveries ------------------------------------------------------------------------


def deliveries(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """Tab "Material deliveries": live orders with material still to come."""
    _require(actor, VIEW, RECORD)
    scope = _Scope(db, actor)
    orders = [
        o
        for o in _orders(db, actor.org_id)
        if o["status"] in OPEN and scope.project(uuid.UUID(o["project_id"]))
    ]
    accepted = _accepted(db, [o["id"] for o in orders])
    challans = _challan_counts(db, [o["id"] for o in orders])
    vendors = _names(db, actor.org_id, {o["vendor_org_id"] for o in orders})
    codes = _codes(db, {o["project_id"] for o in orders})
    on = today()
    out = []
    for o in orders:
        for line in _material_lines(db, o["id"]):
            ordered = Decimal(line["quantity"])
            got = accepted.get((o["id"], line["line_ref"]), Decimal(0))
            if got >= ordered:
                continue
            due = date.fromisoformat(o["delivery_due"])
            uploaded, waiting = challans.get(o["id"], (0, 0))
            out.append(
                {
                    "po_id": o["id"],
                    "po_number": o["number"],
                    "line_ref": line["line_ref"],
                    "project_id": o["project_id"],
                    "project_code": codes.get(o["project_id"], ""),
                    "vendor_org_id": o["vendor_org_id"],
                    "vendor_name": vendors.get(o["vendor_org_id"]),
                    "description": line["description"],
                    "uom": line["uom"],
                    "ordered": str(ordered),
                    "received": str(got),
                    "pending": str(ordered - got),
                    "delivery_due": due,
                    "overdue": due < on,
                    "dispatched_on": o["dispatched_on"],
                    "dispatch_reference": o["dispatch_reference"],
                    "challans_uploaded": uploaded,
                    "challans_awaiting_grn": waiting,
                    "stores": [
                        {"id": str(s.id), "name": s.name, "kind": s.kind}
                        for s in scope.stores(uuid.UUID(o["project_id"]))
                    ],
                }
            )
    out.sort(key=lambda r: (r["delivery_due"], r["po_number"]))
    return out


def _challan_counts(db: Session, po_ids: list[str]) -> dict[str, tuple[int, int]]:
    rows = db.execute(
        text(
            "SELECT c.po_id, count(*) AS n, count(*) FILTER (WHERE g.id IS NULL) AS open"
            " FROM receiving_challans c LEFT JOIN receiving_grns g ON g.challan_id = c.id"
            " WHERE c.po_id = ANY (CAST(:ids AS uuid[])) GROUP BY c.po_id"
        ),
        {"ids": po_ids},
    ).all()
    return {str(r.po_id): (r.n, r.open) for r in rows}


# -- challan ----------------------------------------------------------------------------------


def _lock(db: Session, key: str) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


def _line(db: Session, po_id: str, line_ref: int) -> dict[str, Any]:
    line = next((x for x in _material_lines(db, po_id) if x["line_ref"] == line_ref), None)
    if line is None:
        raise InvalidReceipt("this purchase order has no such material line")
    return line


def record_challan(
    db: Session,
    actor: Principal,
    po_id: uuid.UUID,
    *,
    line_ref: int,
    challan_no: str,
    challan_date: date,
    qty: Any,
    store_id: uuid.UUID,
    vehicle_no: str | None = None,
    lr_no: str | None = None,
    remarks: str | None = None,
    file: tuple[str, bytes] | None = None,
) -> dict[str, Any]:
    _require(actor, RECORD)
    scope = _Scope(db, actor)
    _lock(db, f"receiving:{po_id}")  # before reading its status: it may be being cancelled
    order = _order(db, actor.org_id, po_id)
    project_id = uuid.UUID(order["project_id"])
    if not scope.project(project_id):
        raise NotAvailable()
    if order["status"] not in OPEN:
        raise Conflict(f"purchase order {order['number']} is {order['status']}")
    number = (challan_no or "").strip()
    if not number:
        raise InvalidReceipt("the challan number is needed")
    if challan_date > today():
        raise InvalidReceipt("the challan date cannot be in the future")
    if store_id not in {s.id for s in scope.stores(project_id)}:
        raise InvalidReceipt("choose one of this project's stores that you receive for")
    q = _qty(qty, "the challan quantity")
    line = _line(db, str(po_id), line_ref)
    pending = Decimal(line["quantity"]) - _accepted(db, [str(po_id)]).get(
        (str(po_id), line_ref), Decimal(0)
    )
    if q <= 0 or q > pending:
        raise InvalidReceipt(f"the quantity must be more than 0 and at most the pending {pending}")
    dup = db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM receiving_challans WHERE po_id = :p"
            " AND lower(btrim(challan_no)) = lower(:n))"
        ),
        {"p": po_id, "n": number},
    )
    if dup:
        raise Conflict(f"challan {number} is already recorded for {order['number']}")
    challan_id = uuid.uuid4()
    document_id = None
    if file is not None:
        try:
            document_id = store(
                db,
                org_id=actor.org_id,
                owner_module=MODULE,
                purpose="challan",
                filename=file[0],
                data=file[1],
                subject=("receiving_challan", str(challan_id)),
                uploaded_by=actor.user_id,
            ).id
        except InvalidDocument as exc:
            raise InvalidReceipt(str(exc)) from exc
    db.execute(
        text(
            "INSERT INTO receiving_challans (id, org_id, po_id, po_number, line_ref, project_id,"
            " store_id, challan_no, challan_date, qty, vehicle_no, lr_no, remarks, document_id,"
            " recorded_by) VALUES (:id, :o, :p, :pn, :l, :pr, :s, :n, :d, :q, :v, :lr, :r,"
            " :doc, :u)"
        ),
        {
            "id": challan_id,
            "o": actor.org_id,
            "p": po_id,
            "pn": order["number"],
            "l": line_ref,
            "pr": project_id,
            "s": store_id,
            "n": number[:60],
            "d": challan_date,
            "q": q,
            "v": _clean(vehicle_no, 30),
            "lr": _clean(lr_no, 60),
            "r": _clean(remarks, 500),
            "doc": document_id,
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.challan_recorded",
        actor_user_id=actor.user_id,
        subject_type="receiving_challan",
        subject_id=str(challan_id),
        data={"po": order["number"], "challan_no": number[:60], "qty": str(q)},
    )
    return challan(db, actor, challan_id)


def _challan_row(db: Session, challan_id: uuid.UUID) -> Any:
    row = db.execute(
        text(
            "SELECT c.*, g.id AS grn_id, g.number AS grn_number FROM receiving_challans c"
            " LEFT JOIN receiving_grns g ON g.challan_id = c.id WHERE c.id = :c"
        ),
        {"c": challan_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def _challan_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "po_id": str(row.po_id),
        "po_number": row.po_number,
        "line_ref": row.line_ref,
        "project_id": str(row.project_id),
        "store_id": str(row.store_id),
        "challan_no": row.challan_no,
        "challan_date": row.challan_date,
        "qty": str(row.qty),
        "vehicle_no": row.vehicle_no,
        "lr_no": row.lr_no,
        "remarks": row.remarks,
        "document_id": str(row.document_id) if row.document_id else None,
        "recorded_by": str(row.recorded_by),
        "recorded_at": row.recorded_at,
        "grn_id": str(row.grn_id) if row.grn_id else None,
        "grn_number": row.grn_number,
    }


def challan(db: Session, actor: Principal, challan_id: uuid.UUID) -> dict[str, Any]:
    _require(actor, VIEW, RECORD)
    row = _challan_row(db, challan_id)
    scope = _Scope(db, actor)
    if not scope.project(row.project_id) or not scope.store(row.store_id):
        raise NotAvailable()
    return _challan_view(row)


def challans(db: Session, actor: Principal, po_id: uuid.UUID) -> list[dict[str, Any]]:
    _require(actor, VIEW, RECORD)
    scope = _Scope(db, actor)
    order = _order(db, actor.org_id, po_id)
    if not scope.project(uuid.UUID(order["project_id"])):
        raise NotAvailable()
    rows = db.execute(
        text(
            "SELECT c.*, g.id AS grn_id, g.number AS grn_number FROM receiving_challans c"
            " LEFT JOIN receiving_grns g ON g.challan_id = c.id WHERE c.po_id = :p"
            " ORDER BY c.recorded_at, c.id"
        ),
        {"p": po_id},
    ).all()
    return [_challan_view(r) for r in rows if scope.store(r.store_id)]


# -- goods receipt ----------------------------------------------------------------------------


def _next_number(db: Session, org_id: uuid.UUID, year: int) -> str:
    _lock(db, f"receiving:grn-number:{org_id}")
    prefix = f"GRN-{year}-"
    n = db.scalar(
        text("SELECT count(*) FROM receiving_grns WHERE number LIKE :p"), {"p": f"{prefix}%"}
    )
    return f"{prefix}{int(n or 0) + 1:04d}"


def record_grn(
    db: Session,
    actor: Principal,
    challan_id: uuid.UUID,
    *,
    qty_received: Any,
    qty_rejected: Any = 0,
    quality: str = "passed",
    received_on: date | None = None,
    remarks: str | None = None,
    department_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    _require(actor, RECORD)
    row = _challan_row(db, challan_id)
    scope = _Scope(db, actor)
    if not scope.project(row.project_id) or not scope.store(row.store_id):
        raise NotAvailable()
    try:
        dept = routing.department_for(db, row.project_id, department_id)
    except routing.InvalidRoute as exc:
        raise InvalidReceipt(str(exc)) from exc
    if quality not in QUALITY:
        raise InvalidReceipt(f"quality inspection must be one of: {', '.join(QUALITY)}")
    on = received_on or today()
    if on > today():
        raise InvalidReceipt("the received-on date cannot be in the future")
    if on < row.challan_date:
        raise InvalidReceipt("material cannot be received before the challan date")
    got, rejected = _qty(qty_received, "the received quantity"), _qty(qty_rejected, "rejected")
    if got <= 0:
        raise InvalidReceipt("the received quantity must be more than 0")
    if rejected > got:
        raise InvalidReceipt("more cannot be rejected than was received")
    if quality == "rejected" and rejected != got:
        raise InvalidReceipt("a rejected inspection rejects everything received")
    _lock(db, f"receiving:{row.po_id}")
    if db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM receiving_grns WHERE challan_id = :c)"),
        {"c": challan_id},
    ):
        raise Conflict(f"challan {row.challan_no} already has a GRN")
    order = _order(db, actor.org_id, row.po_id)
    if order["status"] not in OPEN:
        raise Conflict(f"purchase order {order['number']} is {order['status']}")
    line = _line(db, str(row.po_id), row.line_ref)
    pending = Decimal(line["quantity"]) - _accepted(db, [str(row.po_id)]).get(
        (str(row.po_id), row.line_ref), Decimal(0)
    )
    if got > pending:
        raise InvalidReceipt(f"at most the pending {pending} can be received")
    accepted = got - rejected
    item = get_item(db, uuid.UUID(line["item_ref"])) if line["item_ref"] else None
    item_code = item["item_code"] if item else None
    grn_id = uuid.uuid4()
    number = _next_number(db, actor.org_id, on.year)
    db.execute(
        text(
            "INSERT INTO receiving_grns (id, org_id, number, challan_id, po_id, line_ref,"
            " project_id, store_id, item_code, qty_received, qty_rejected, qty_accepted,"
            " quality, received_on, remarks, recorded_by, department_id) VALUES (:id, :o, :n,"
            " :c, :p, :l, :pr, :s, :ic, :qr, :qx, :qa, :qc, :d, :r, :u, :dep)"
        ),
        {
            "dep": dept,
            "id": grn_id,
            "o": actor.org_id,
            "n": number,
            "c": challan_id,
            "p": row.po_id,
            "l": row.line_ref,
            "pr": row.project_id,
            "s": row.store_id,
            "ic": item_code,
            "qr": got,
            "qx": rejected,
            "qa": accepted,
            "qc": quality,
            "d": on,
            "r": _clean(remarks, 1000),
            "u": actor.user_id,
        },
    )
    if accepted > 0 and item_code:
        receive(
            db,
            org_id=actor.org_id,
            store_id=row.store_id,
            item_code=item_code,
            description=line["description"],
            uom=line["uom"],
            qty=accepted,
            rate_paise=int(line["basic_rate_paise"]),
            source_module=MODULE,
            source_event_id=f"grn:{grn_id}",
            hsn_code=item.get("hsn_code") if item else None,
            material_item_id=uuid.UUID(line["item_ref"]),
            reference=f"{number} / {order['number']} / challan {row.challan_no}",
            by=actor.user_id,
        )
    if accepted > 0 and line["project_line_id"]:
        record_quantity(
            db,
            org_id=actor.org_id,
            project_line_id=uuid.UUID(line["project_line_id"]),
            kind="received",
            qty=accepted,
            source_module=MODULE,
            source_event_id=f"grn:{grn_id}",
        )
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="receiving.grn_recorded",
        version=1,
        payload={
            "grn_id": str(grn_id),
            "number": number,
            "po_id": str(row.po_id),
            "po_number": order["number"],
            "line_ref": row.line_ref,
            "vendor_org_id": order["vendor_org_id"],
            "project_id": str(row.project_id),
            "store_id": str(row.store_id),
            "qty_received": str(got),
            "qty_rejected": str(rejected),
            "qty_accepted": str(accepted),
            "received_on": on.isoformat(),
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.grn_recorded",
        actor_user_id=actor.user_id,
        subject_type="receiving_grn",
        subject_id=str(grn_id),
        data={
            "number": number,
            "note": f"{order['number']}: {accepted.normalize():f} accepted"
            + (f", {rejected.normalize():f} rejected" if rejected else ""),
            "po": order["number"],
            "challan_no": row.challan_no,
            "accepted": str(accepted),
            "rejected": str(rejected),
        },
    )
    return grn(db, actor, grn_id)


_GRN_SQL = (
    "SELECT g.*, c.challan_no, c.challan_date, c.po_number, f.confirmed_by, f.confirmed_at,"
    " f.remarks AS confirm_remarks FROM receiving_grns g"
    " JOIN receiving_challans c ON c.id = g.challan_id"
    " LEFT JOIN receiving_confirmations f ON f.grn_id = g.id"
)


def _grn_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "number": row.number,
        "po_id": str(row.po_id),
        "po_number": row.po_number,
        "line_ref": row.line_ref,
        "challan_id": str(row.challan_id),
        "challan_no": row.challan_no,
        "challan_date": row.challan_date,
        "project_id": str(row.project_id),
        "store_id": str(row.store_id),
        "item_code": row.item_code,
        "qty_received": str(row.qty_received),
        "qty_rejected": str(row.qty_rejected),
        "qty_accepted": str(row.qty_accepted),
        "quality": row.quality,
        "received_on": row.received_on,
        "remarks": row.remarks,
        "recorded_by": str(row.recorded_by),
        "recorded_at": row.recorded_at,
        "confirmed": row.confirmed_at is not None,
        "confirmed_by": str(row.confirmed_by) if row.confirmed_by else None,
        "confirmed_at": row.confirmed_at,
        "confirm_remarks": row.confirm_remarks,
        "department_id": str(row.department_id) if row.department_id else None,
    }


def grn(db: Session, actor: Principal, grn_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(text(_GRN_SQL + " WHERE g.id = :g"), {"g": grn_id}).one_or_none()
    if row is not None and routing.confirmer(db, row.project_id, row.department_id) == (
        actor.user_id
    ):
        return _grn_view(row)  # the department head who confirms it (R-1)
    _require(actor, VIEW, RECORD, CONFIRM)
    scope = _Scope(db, actor)
    if row is None or not scope.project(row.project_id) or not scope.store(row.store_id):
        raise NotAvailable()
    return _grn_view(row)


def grns(db: Session, actor: Principal, *, awaiting_confirmation: bool = False) -> list[Any]:
    """Tab "Challans & material GRNs" (newest first), or the in-charge's queue: the GRNs
    this person may confirm (R-1: the department head, or anyone with the right)."""
    if awaiting_confirmation:
        if CONFIRM not in actor.permissions and not routing.heads_any(db, actor):
            _require(actor, CONFIRM)
        rows = db.execute(
            text(_GRN_SQL + " WHERE f.grn_id IS NULL ORDER BY g.recorded_at DESC, g.id")
        ).all()
        scope = _Scope(db, actor)
        return [
            _grn_view(r)
            for r in rows
            if routing.may_confirm(db, actor, r.project_id, r.department_id)
            and (
                routing.confirmer(db, r.project_id, r.department_id) == actor.user_id
                or (scope.project(r.project_id) and scope.store(r.store_id))
            )
        ]
    _require(actor, VIEW, RECORD, CONFIRM)
    scope = _Scope(db, actor)
    rows = db.execute(text(_GRN_SQL + " ORDER BY g.recorded_at DESC, g.id")).all()
    return [_grn_view(r) for r in rows if scope.project(r.project_id) and scope.store(r.store_id)]


def at_store(
    db: Session, actor: Principal, store_id: uuid.UUID, *, limit: int = 8
) -> dict[str, Any]:
    """The goods receipts of one store: how many, and the latest with their challan's copy."""
    mine = [g for g in grns(db, actor) if g["store_id"] == str(store_id)]
    copies: dict[str, uuid.UUID] = {
        str(r.id): r.document_id
        for r in db.execute(
            text(
                "SELECT id, document_id FROM receiving_challans"
                " WHERE id = ANY(:ids) AND document_id IS NOT NULL"
            ),
            {"ids": [uuid.UUID(g["challan_id"]) for g in mine]},
        )
    }
    rows = []
    for g in mine[:limit]:
        paper = copies.get(g["challan_id"])
        found = get_document(db, paper, owner_module=MODULE) if paper else None
        rows.append({**g, "challan_file": found.safe_filename if found else None})
    return {"count": len(mine), "copies": len(copies), "rows": rows}


def confirm(
    db: Session, actor: Principal, grn_id: uuid.UUID, *, remarks: str | None = None
) -> dict[str, Any]:
    """The engineering in-charge confirms the receipt (prototype "Confirm receipt"); on a
    project that routes to department heads, the head of the GRN's department (R-1)."""
    if actor.org_kind is not OrgKind.BUYER:
        raise NotAvailable()
    current = grn(db, actor, grn_id)
    routing.check_confirm(db, actor, current["project_id"], current["department_id"])
    if current["confirmed"]:
        raise Conflict(f"{current['number']} is already confirmed")
    db.execute(
        text(
            "INSERT INTO receiving_confirmations (grn_id, org_id, confirmed_by, remarks)"
            " VALUES (:g, :o, :u, :r) ON CONFLICT DO NOTHING"
        ),
        {"g": grn_id, "o": actor.org_id, "u": actor.user_id, "r": _clean(remarks, 500)},
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.grn_confirmed",
        actor_user_id=actor.user_id,
        subject_type="receiving_grn",
        subject_id=str(grn_id),
        data={"number": current["number"]},
    )
    return grn(db, actor, grn_id)


def of_project(rows: list[dict[str, Any]], project_id: uuid.UUID | None) -> list[dict[str, Any]]:
    """The rows of one project, or all of them when none is chosen."""
    return [r for r in rows if project_id is None or str(r["project_id"]) == str(project_id)]


def summary(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The screen's count boxes."""
    expected = of_project(deliveries(db, actor), project_id)
    history = of_project(grns(db, actor), project_id)
    out: dict[str, Any] = {
        "expected_deliveries": len(expected),
        "overdue": sum(1 for d in expected if d["overdue"]),
        "challans_awaiting_grn": sum(d["challans_awaiting_grn"] for d in expected),
        "grns_recorded": len(history),
        "awaiting_confirmation": None,
    }
    if CONFIRM in actor.permissions:
        out["awaiting_confirmation"] = sum(1 for g in history if not g["confirmed"])
    return out


def received_by_order(db: Session, po_ids: list[str] | None = None) -> dict[str, Any]:
    """Accepted quantity per purchase order line, for other modules (own company)."""
    return {f"{k[0]}:{k[1]}": str(v) for k, v in _accepted(db, po_ids).items()}


def goods_arrived(db: Session, po_id: uuid.UUID) -> bool:
    """Has the vendor delivered against this order (own company)? Yes when any quantity was
    accepted, or a challan still waits for its GRN. Goods that were all rejected do not
    count. A delivery being recorded at this moment is waited for."""
    _lock(db, f"receiving:{po_id}")
    if any(q > 0 for q in _accepted(db, [str(po_id)]).values()):
        return True
    return _challan_counts(db, [str(po_id)]).get(str(po_id), (0, 0))[1] > 0


def deliveries_by_order(
    db: Session, po_ids: list[str] | None = None
) -> dict[str, list[dict[str, str]]]:
    """What arrived against each purchase order, day by day (own company): received and
    accepted quantity per receipt date, oldest first. The vendor score (VP-1) reads it to
    tell whether an order arrived by its due date and how much of it passed inspection."""
    rows = db.execute(
        text(
            "SELECT po_id, received_on, sum(qty_received) AS got, sum(qty_accepted) AS ok"
            " FROM receiving_grns"
            " WHERE (CAST(:ids AS uuid[]) IS NULL OR po_id = ANY (CAST(:ids AS uuid[])))"
            " GROUP BY po_id, received_on ORDER BY po_id, received_on"
        ),
        {"ids": po_ids},
    ).all()
    out: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        out.setdefault(str(r.po_id), []).append(
            {
                "received_on": r.received_on.isoformat(),
                "received": str(r.got),
                "accepted": str(r.ok),
            }
        )
    return out
