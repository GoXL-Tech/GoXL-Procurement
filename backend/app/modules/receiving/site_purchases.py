"""Site purchases (prototype "Receive Material", tab "Site purchases (up to Rs 50,000)").

A small purchase bought at site without a PO: the challan and the vendor's bill recorded
together, and "the bill goes straight to Accounts for payment" (prototype). BR-406: the
total including GST may not exceed Rs 50,000; above it a requisition is raised instead.

- Project, receiving store (the person's own, BR-404), department, vendor, challan number
  and date, material, quantity and unit, taxable value, GST % (0 / 5 / 12 / 18 / 28), bill
  number and date, the challan and the vendor's invoice as photos or PDFs.
- Vendor: one the company has approved (decision of 9 Dec 2026). The prototype also lets a
  walk-in shop be typed in; Accounts can pay only an approved vendor with a verified bank
  account, so a walk-in shop is added as a vendor first.
- Bill: sent to Bills & Payables through the bill desk port, due 15 days after the bill date
  (prototype). No bill number yet (bill awaited): a system number `SPB-<0001>` is used, as in
  the prototype. The same bill number of the same vendor is refused there.
- Stock: when the material is picked from Material Master, stock goes up at the store,
  once, at the taxable rate per unit. A free-text item (consumables used at once) is
  recorded without stock.
- Numbered `SPC-<year>-<0001>`; the engineering in-charge confirms it.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import OrgKind, Principal
from app.modules.inventory.public import receive
from app.modules.materials.public import get_item
from app.modules.receiving import ports, routing
from app.modules.receiving.files import attach, attachments
from app.modules.receiving.service import (
    CONFIRM,
    MODULE,
    RECORD,
    VIEW,
    InvalidReceipt,
    _clean,
    _codes,
    _lock,
    _names,
    _qty,
    _require,
    _Scope,
    today,
)
from app.modules.vendors.public import is_eligible
from app.platform.audit.public import record
from app.platform.projects.public import departments

KIND = "site_purchase"
LIMIT_PAISE = 50_000_00  # BR-406: Rs 50,000 including GST
GST_RATES_BP = (0, 500, 1200, 1800, 2800)


def _gst(taxable_paise: int, gst_bp: int) -> int:
    return int((Decimal(taxable_paise) * gst_bp / 10000).quantize(Decimal(1), ROUND_HALF_UP))


def _next_number(db: Session, org_id: uuid.UUID, year: int) -> str:
    _lock(db, f"receiving:spc-number:{org_id}")
    prefix = f"SPC-{year}-"
    n = db.scalar(
        text("SELECT count(*) FROM receiving_site_purchases WHERE number LIKE :p"),
        {"p": f"{prefix}%"},
    )
    return f"{prefix}{int(n or 0) + 1:04d}"


def record_site_purchase(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    store_id: uuid.UUID,
    vendor_org_id: uuid.UUID,
    challan_no: str,
    challan_date: date,
    description: str | None,
    qty: Any,
    uom: str | None,
    taxable_paise: int,
    gst_bp: int,
    bill_no: str | None = None,
    bill_date: date | None = None,
    department: str | None = None,
    department_id: uuid.UUID | None = None,
    material_item_id: uuid.UUID | None = None,
    challan_files: list[tuple[str, bytes]] | None = None,
    invoice_files: list[tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    _require(actor, RECORD)
    scope = _Scope(db, actor)
    if not scope.project(project_id):
        raise NotAvailable()
    if store_id not in {s.id for s in scope.stores(project_id)}:
        raise InvalidReceipt("choose one of this project's stores that you receive for")
    try:
        dept = routing.department_for(db, project_id, department_id)
    except routing.InvalidRoute as exc:
        raise InvalidReceipt(str(exc)) from exc
    if dept is not None and not (department or "").strip():
        department = next(d.name for d in departments(db, project_id) if d.id == dept)
    if not is_eligible(db, actor.org_id, vendor_org_id):
        raise InvalidReceipt("site purchases are only from vendors your company has approved")
    number_in = (challan_no or "").strip()
    if not number_in:
        raise InvalidReceipt("the challan number is needed")
    on = today()
    if challan_date > on:
        raise InvalidReceipt("the challan date cannot be in the future")
    billed_on = bill_date or on
    if billed_on > on:
        raise InvalidReceipt("the bill date cannot be in the future")
    item = None
    if material_item_id is not None:
        try:
            item = get_item(db, material_item_id)
        except LookupError as exc:
            raise InvalidReceipt("no such material in Material Master") from exc
    what = (description or "").strip() or (item["description"] if item else "")
    if not what:
        raise InvalidReceipt("say what material was received")
    unit = (uom or "").strip() or (item["uom"] if item else "")
    if not unit:
        raise InvalidReceipt("give the unit")
    q = _qty(qty, "the quantity")
    if q <= 0:
        raise InvalidReceipt("the quantity must be more than 0")
    if gst_bp not in GST_RATES_BP:
        raise InvalidReceipt("GST must be 0, 5, 12, 18 or 28 %")
    if taxable_paise <= 0:
        raise InvalidReceipt("the taxable value must be more than 0")
    total = taxable_paise + _gst(taxable_paise, gst_bp)
    if total > LIMIT_PAISE:
        raise InvalidReceipt(
            "above the Rs 50,000 limit for site purchases (BR-406): raise a requisition instead"
        )
    _lock(db, f"receiving:site:{actor.org_id}:{vendor_org_id}")
    if db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM receiving_site_purchases WHERE vendor_org_id = :v"
            " AND lower(btrim(challan_no)) = lower(:n))"
        ),
        {"v": vendor_org_id, "n": number_in},
    ):
        raise Conflict(f"challan {number_in} of this vendor is already recorded")
    purchase_id = uuid.uuid4()
    number = _next_number(db, actor.org_id, on.year)
    bill_awaited = not (bill_no or "").strip()
    bill_number = f"SPB-{number[-4:]}" if bill_awaited else str(bill_no).strip()[:40]
    bill = ports.send_bill(
        db,
        actor,
        vendor_org_id=vendor_org_id,
        invoice_no=bill_number,
        invoice_date=billed_on,
        amount_paise=total,
        description=f"{what} (site purchase {number}, challan {number_in})"[:300],
        gst_rate_bp=gst_bp,
        project_id=project_id,
        note="bill awaited from the vendor" if bill_awaited else None,
        hsn_sac=item.get("hsn_code") if item else None,
    )
    if bill is None:
        raise InvalidReceipt(
            "Bills & Payables is not on for your company, so the bill cannot reach Accounts"
        )
    db.execute(
        text(
            "INSERT INTO receiving_site_purchases (id, org_id, number, project_id, store_id,"
            " department, vendor_org_id, challan_no, challan_date, description,"
            " material_item_id, item_code, qty, uom, taxable_paise, gst_bp, total_paise,"
            " bill_no, bill_date, bill_awaited, bill_id, recorded_by, department_id) VALUES"
            " (:id, :o, :n, :p, :s, :dep, :v, :c, :cd, :desc, :mi, :ic, :q, :u, :t, :g, :tot,"
            " :b, :bd, :ba, :bid, :by, :depid)"
        ),
        {
            "depid": dept,
            "id": purchase_id,
            "o": actor.org_id,
            "n": number,
            "p": project_id,
            "s": store_id,
            "dep": _clean(department, 80),
            "v": vendor_org_id,
            "c": number_in[:60],
            "cd": challan_date,
            "desc": what[:300],
            "mi": material_item_id,
            "ic": item["item_code"] if item else None,
            "q": q,
            "u": unit[:16],
            "t": taxable_paise,
            "g": gst_bp,
            "tot": total,
            "b": bill_number,
            "bd": billed_on,
            "ba": bill_awaited,
            "bid": bill["id"],
            "by": actor.user_id,
        },
    )
    if item is not None:
        receive(
            db,
            org_id=actor.org_id,
            store_id=store_id,
            item_code=item["item_code"],
            description=item["description"],
            uom=item["uom"],
            qty=q,
            rate_paise=int((Decimal(taxable_paise) / q).quantize(Decimal(1), ROUND_HALF_UP)),
            source_module=MODULE,
            source_event_id=f"site:{purchase_id}",
            hsn_code=item.get("hsn_code"),
            material_item_id=material_item_id,
            reference=f"{number} / challan {number_in}",
            by=actor.user_id,
        )
    for name, data in challan_files or []:
        attach(db, actor, KIND, purchase_id, "challan", name, data)
    for name, data in invoice_files or []:
        attach(db, actor, KIND, purchase_id, "invoice", name, data)
    record(
        db,
        org_id=actor.org_id,
        action="receiving.site_purchase_recorded",
        actor_user_id=actor.user_id,
        subject_type="receiving_site_purchase",
        subject_id=str(purchase_id),
        data={"number": number, "bill": bill_number, "total_paise": total},
    )
    return site_purchase(db, actor, purchase_id)


_SQL = (
    "SELECT s.*, f.confirmed_by, f.confirmed_at, f.remarks AS confirm_remarks"
    " FROM receiving_site_purchases s LEFT JOIN receiving_receipt_confirmations f"
    " ON f.kind = 'site_purchase' AND f.subject_id = s.id"
)


def _view(db: Session, row: Any, vendor: str | None, code: str) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "number": row.number,
        "project_id": str(row.project_id),
        "project_code": code,
        "store_id": str(row.store_id),
        "department": row.department,
        "department_id": str(row.department_id) if row.department_id else None,
        "vendor_org_id": str(row.vendor_org_id),
        "vendor_name": vendor,
        "challan_no": row.challan_no,
        "challan_date": row.challan_date,
        "description": row.description,
        "item_code": row.item_code,
        "qty": str(row.qty),
        "uom": row.uom,
        "taxable_paise": row.taxable_paise,
        "gst_bp": row.gst_bp,
        "gst_paise": row.total_paise - row.taxable_paise,
        "total_paise": row.total_paise,
        "stock_updated": row.item_code is not None,
        "bill_no": row.bill_no,
        "bill_date": row.bill_date,
        "bill_awaited": row.bill_awaited,
        "bill_id": str(row.bill_id),
        "files": attachments(db, KIND, row.id),
        "recorded_by": str(row.recorded_by),
        "recorded_at": row.recorded_at,
        "confirmed": row.confirmed_at is not None,
        "confirmed_by": str(row.confirmed_by) if row.confirmed_by else None,
        "confirmed_at": row.confirmed_at,
        "confirm_remarks": row.confirm_remarks,
    }


def _views(db: Session, actor: Principal, rows: list[Any]) -> list[dict[str, Any]]:
    vendors = _names(db, actor.org_id, {str(r.vendor_org_id) for r in rows})
    codes = _codes(db, {str(r.project_id) for r in rows})
    return [
        _view(db, r, vendors.get(str(r.vendor_org_id)), codes.get(str(r.project_id), ""))
        for r in rows
    ]


def site_purchase(db: Session, actor: Principal, purchase_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(text(_SQL + " WHERE s.id = :s"), {"s": purchase_id}).one_or_none()
    if row is not None and routing.confirmer(db, row.project_id, row.department_id) == (
        actor.user_id
    ):
        return _views(db, actor, [row])[0]  # the department head who confirms it (R-1)
    _require(actor, VIEW, RECORD, CONFIRM)
    scope = _Scope(db, actor)
    if row is None or not scope.project(row.project_id) or not scope.store(row.store_id):
        raise NotAvailable()
    return _views(db, actor, [row])[0]


def site_purchases(
    db: Session, actor: Principal, *, awaiting_confirmation: bool = False
) -> list[dict[str, Any]]:
    if awaiting_confirmation:
        if CONFIRM not in actor.permissions and not routing.heads_any(db, actor):
            _require(actor, CONFIRM)
        rows = db.execute(
            text(_SQL + " WHERE f.subject_id IS NULL ORDER BY s.recorded_at DESC, s.id")
        ).all()
        scope = _Scope(db, actor)
        return _views(
            db,
            actor,
            [
                r
                for r in rows
                if routing.may_confirm(db, actor, r.project_id, r.department_id)
                and (
                    routing.confirmer(db, r.project_id, r.department_id) == actor.user_id
                    or (scope.project(r.project_id) and scope.store(r.store_id))
                )
            ],
        )
    _require(actor, VIEW, RECORD, CONFIRM)
    scope = _Scope(db, actor)
    rows = db.execute(text(_SQL + " ORDER BY s.recorded_at DESC, s.id")).all()
    return _views(
        db,
        actor,
        [r for r in rows if scope.project(r.project_id) and scope.store(r.store_id)],
    )


def confirm(
    db: Session, actor: Principal, purchase_id: uuid.UUID, *, remarks: str | None = None
) -> dict[str, Any]:
    if actor.org_kind is not OrgKind.BUYER:
        raise NotAvailable()
    current = site_purchase(db, actor, purchase_id)
    routing.check_confirm(db, actor, current["project_id"], current["department_id"])
    if current["confirmed"]:
        raise Conflict(f"{current['number']} is already confirmed")
    db.execute(
        text(
            "INSERT INTO receiving_receipt_confirmations (kind, subject_id, org_id,"
            " confirmed_by, remarks) VALUES ('site_purchase', :s, :o, :u, :r)"
            " ON CONFLICT DO NOTHING"
        ),
        {"s": purchase_id, "o": actor.org_id, "u": actor.user_id, "r": _clean(remarks, 500)},
    )
    record(
        db,
        org_id=actor.org_id,
        action="receiving.site_purchase_confirmed",
        actor_user_id=actor.user_id,
        subject_type="receiving_site_purchase",
        subject_id=str(purchase_id),
        data={"number": current["number"]},
    )
    return site_purchase(db, actor, purchase_id)
