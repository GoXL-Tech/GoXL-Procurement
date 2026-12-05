"""Reusable material (prototype "Inventory & Assets", Reusable material tab; `Inv.reuseVals`,
`reuseModal`, `addReuse`).

Formwork, scaffolding and the like are bought once and used for a planned number of cycles.
Each cycle amortises cost x (1 - 5 % residual) / planned cycles per unit and is charged to the
lot's project. Damaged or lost pieces are written off at their remaining book value. A
transfer moves pieces with their cycles used; joining a lot of the same material and cost at
the target averages the cycles used, as the prototype does.
"""

from __future__ import annotations

import json
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.inventory import access
from app.modules.inventory.assets import MANAGE, SALVAGE, _place, _visible, today
from app.modules.inventory.stock import MOVE
from app.platform.audit.public import record
from app.platform.projects.public import get as get_project

Q3 = Decimal("0.001")
FIELDS = (
    "id, lot_no, name, uom, qty, unit_cost_paise, max_uses, uses, project_id, store_id, status,"
    " hsn_code, vendor_name, purchase_date, created_at"
)


def values(r: dict[str, Any]) -> dict[str, int | Decimal]:
    """The prototype's `Inv.reuseVals`, in paise."""
    qty, unit = Decimal(r["qty"]), Decimal(r["unit_cost_paise"])
    per = unit * Decimal(1 - SALVAGE) / r["max_uses"]
    acc = min(r["uses"], r["max_uses"]) * per * qty
    gross = unit * qty
    return {
        "per_cycle_paise": per,
        "amortised_paise": int(acc.to_integral_value(ROUND_HALF_UP)),
        "book_value_paise": int((gross - acc).to_integral_value(ROUND_HALF_UP)),
        "gross_paise": int(gross.to_integral_value(ROUND_HALF_UP)),
        "cycles_left": max(0, r["max_uses"] - r["uses"]),
    }


def _view(db: Session, row: Any) -> dict[str, Any]:
    r = dict(row)
    v = values(r)
    project = get_project(db, r["project_id"])
    store = (
        db.scalar(text("SELECT name FROM inventory_stores WHERE id = :s"), {"s": r["store_id"]})
        if r["store_id"]
        else None
    )
    return {
        **r,
        "qty": str(Decimal(r["qty"])),
        "project_code": project.code if project else None,
        "store_name": store,
        **v,
        "per_cycle_paise": str(Decimal(v["per_cycle_paise"]).quantize(Decimal("0.01"))),
    }


def _row(db: Session, lot_id: uuid.UUID, lock: bool = False) -> Any:
    sql = f"SELECT {FIELDS} FROM inventory_reusable_lots WHERE id = :l"  # noqa: S608
    return db.execute(text(sql + (" FOR UPDATE" if lock else "")), {"l": lot_id}).mappings().first()


def _visible_row(db: Session, principal: Principal, lot_id: uuid.UUID, lock: bool = False) -> Any:
    row = _row(db, lot_id, lock)
    if row is None or not _visible(db, principal, row):
        raise NotAvailable()
    return row


def _event(
    db: Session,
    actor: Principal,
    lot_id: uuid.UUID,
    kind: str,
    *,
    qty: Decimal | None = None,
    cycles: int | None = None,
    amount: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    safe = json.loads(json.dumps(details or {}, default=str))
    db.execute(
        text(
            "INSERT INTO inventory_reusable_events (id, org_id, lot_id, kind, qty, cycles,"
            " amount_paise, details, created_by) VALUES (:id, :o, :l, :k, :q, :c, :a,"
            " CAST(:d AS jsonb), :u)"
        ),
        {
            "id": uuid.uuid4(),
            "o": actor.org_id,
            "l": lot_id,
            "k": kind,
            "q": qty,
            "c": cycles,
            "a": amount,
            "d": json.dumps(safe),
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"inventory.reusable_{kind}",
        actor_user_id=actor.user_id,
        subject_type="reusable_lot",
        subject_id=str(lot_id),
        data={
            **safe,
            "qty": str(qty) if qty is not None else None,
            "cycles": cycles,
            "amount_paise": amount,
        },
    )


def list_lots(
    db: Session, principal: Principal, *, project_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    sql = f"SELECT {FIELDS} FROM inventory_reusable_lots WHERE qty > 0"  # noqa: S608
    params: dict[str, Any] = {}
    if project_id is not None:
        sql += " AND project_id = :p"
        params["p"] = project_id
    rows = db.execute(text(sql + " ORDER BY name, lot_no"), params).mappings().all()
    return [_view(db, r) for r in rows if _visible(db, principal, r)]


def get_lot(db: Session, principal: Principal, lot_id: uuid.UUID) -> dict[str, Any]:
    row = _visible_row(db, principal, lot_id)
    events = db.execute(
        text(
            "SELECT kind, qty, cycles, amount_paise, details, created_by, created_at"
            " FROM inventory_reusable_events WHERE lot_id = :l ORDER BY created_at DESC"
        ),
        {"l": lot_id},
    ).mappings()
    return {
        **_view(db, row),
        "history": [
            {**dict(e), "qty": str(e["qty"]) if e["qty"] is not None else None} for e in events
        ],
    }


def _next_no(db: Session, code: str) -> str:
    prefix = "RM-" + "".join(ch for ch in code.upper() if ch.isalnum())[:6] + "-"
    k = int(
        db.scalar(
            text("SELECT count(*) FROM inventory_reusable_lots WHERE lot_no LIKE :p"),
            {"p": prefix + "%"},
        )
        or 0
    )
    while True:
        k += 1
        if not db.scalar(
            text("SELECT 1 FROM inventory_reusable_lots WHERE lot_no = :n"), {"n": f"{prefix}{k}"}
        ):
            return f"{prefix}{k}"


def _insert(
    db: Session,
    actor: Principal,
    *,
    project_code: str,
    name: str,
    uom: str,
    qty: Decimal,
    unit_cost_paise: int,
    max_uses: int,
    uses: int,
    project_id: uuid.UUID,
    store_id: uuid.UUID | None,
    hsn_code: str | None,
    vendor_name: str | None,
    purchase_date: Any,
) -> uuid.UUID:
    lot_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO inventory_reusable_lots (id, org_id, lot_no, name, uom, qty,"
            " unit_cost_paise, max_uses, uses, project_id, store_id, status, hsn_code,"
            " vendor_name, purchase_date, created_by) VALUES (:id, :o, :no, :n, :u, :q, :c, :m,"
            " :used, :p, :s, :st, :h, :v, :d, :by)"
        ),
        {
            "id": lot_id,
            "o": actor.org_id,
            "no": _next_no(db, project_code),
            "n": name[:200],
            "u": uom[:16],
            "q": qty,
            "c": unit_cost_paise,
            "m": max_uses,
            "used": uses,
            "p": project_id,
            "s": store_id,
            "st": "fully_amortised" if uses >= max_uses else "in_use",
            "h": hsn_code,
            "v": vendor_name,
            "d": purchase_date,
            "by": actor.user_id,
        },
    )
    return lot_id


def add_lot(
    db: Session,
    actor: Principal,
    *,
    name: str,
    project_id: uuid.UUID,
    qty: Decimal,
    uom: str,
    unit_cost_paise: int,
    max_uses: int,
    store_id: uuid.UUID | None = None,
    hsn_code: str | None = None,
    vendor_name: str | None = None,
) -> dict[str, Any]:
    access.require(actor, MANAGE)
    project = _place(db, actor, project_id, store_id)
    name = (name or "").strip()
    q = Decimal(str(qty)).quantize(Q3, rounding=ROUND_HALF_UP)
    if not name or q <= 0 or unit_cost_paise <= 0 or max_uses <= 0 or not (uom or "").strip():
        raise Conflict("fill all fields")
    lot_id = _insert(
        db,
        actor,
        project_code=project.code,
        name=name,
        uom=uom.strip(),
        qty=q,
        unit_cost_paise=unit_cost_paise,
        max_uses=max_uses,
        uses=0,
        project_id=project_id,
        store_id=store_id,
        hsn_code="".join(ch for ch in (hsn_code or "") if ch.isdigit())[:8] or None,
        vendor_name=(vendor_name or "").strip()[:200] or None,
        purchase_date=today(),
    )
    _event(db, actor, lot_id, "added", qty=q, amount=int(q * unit_cost_paise))
    return get_lot(db, actor, lot_id)


def record_cycle(
    db: Session,
    actor: Principal,
    lot_id: uuid.UUID,
    *,
    cycles: int = 1,
    damaged_qty: Decimal = Decimal(0),
) -> dict[str, Any]:
    """One re-deployment uses one of the planned cycles; damaged / lost pieces are written
    off at their remaining book value (prototype `reuseModal` "cycle")."""
    access.require(actor, MOVE)
    row = _visible_row(db, actor, lot_id, lock=True)
    n = max(1, int(cycles))
    damaged = Decimal(str(damaged_qty or 0)).quantize(Q3, rounding=ROUND_HALF_UP)
    qty = Decimal(row["qty"])
    if damaged < 0 or damaged > qty:
        raise Conflict("damaged quantity exceeds the lot quantity")
    per = values(dict(row))["per_cycle_paise"]
    assert isinstance(per, Decimal)
    amortised = int((per * qty * n).to_integral_value(ROUND_HALF_UP))
    uses = row["uses"] + n
    loss = 0
    if damaged > 0:
        unit = Decimal(row["unit_cost_paise"])
        loss = int(
            (damaged * (unit - per * min(uses, row["max_uses"]))).to_integral_value(ROUND_HALF_UP)
        )
    db.execute(
        text("UPDATE inventory_reusable_lots SET uses = :u, qty = :q, status = :s WHERE id = :l"),
        {
            "u": uses,
            "q": qty - damaged,
            "s": "fully_amortised" if uses >= row["max_uses"] else row["status"],
            "l": lot_id,
        },
    )
    _event(
        db,
        actor,
        lot_id,
        "cycle",
        qty=damaged or None,
        cycles=n,
        amount=amortised,
        details={"written_off_paise": loss, "charged_to_project_id": row["project_id"]},
    )
    out = get_lot(db, actor, lot_id)
    return {**out, "amortised_now_paise": amortised, "written_off_paise": loss}


def transfer(
    db: Session,
    actor: Principal,
    lot_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    qty: Decimal,
    store_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Cycles and book value move with the material (prototype `reuseModal` "transfer")."""
    access.require(actor, MOVE)
    row = _visible_row(db, actor, lot_id, lock=True)
    project = _place(db, actor, project_id, store_id)
    n = Decimal(str(qty)).quantize(Q3, rounding=ROUND_HALF_UP)
    have = Decimal(row["qty"])
    if n <= 0 or n > have:
        raise Conflict(f"enter a quantity up to {have}")
    if project_id == row["project_id"] and store_id == row["store_id"]:
        raise Conflict("choose a different site or project")
    target = db.execute(
        text(
            "SELECT id, qty, uses FROM inventory_reusable_lots WHERE name = :n AND project_id = :p"
            " AND store_id IS NOT DISTINCT FROM :s AND unit_cost_paise = :c AND id <> :l"
            " AND max_uses = :m FOR UPDATE"
        ),
        {
            "n": row["name"],
            "p": project_id,
            "s": store_id,
            "c": row["unit_cost_paise"],
            "m": row["max_uses"],
            "l": lot_id,
        },
    ).first()
    if target is not None:
        tq = Decimal(target.qty)
        uses = int(
            ((target.uses * tq + row["uses"] * n) / (tq + n)).to_integral_value(ROUND_HALF_UP)
        )
        db.execute(
            text("UPDATE inventory_reusable_lots SET qty = :q, uses = :u WHERE id = :t"),
            {"q": tq + n, "u": uses, "t": target.id},
        )
        to_id = target.id
    else:
        to_id = _insert(
            db,
            actor,
            project_code=project.code,
            name=row["name"],
            uom=row["uom"],
            qty=n,
            unit_cost_paise=row["unit_cost_paise"],
            max_uses=row["max_uses"],
            uses=row["uses"],
            project_id=project_id,
            store_id=store_id,
            hsn_code=row["hsn_code"],
            vendor_name=row["vendor_name"],
            purchase_date=row["purchase_date"],
        )
    db.execute(
        text("UPDATE inventory_reusable_lots SET qty = :q WHERE id = :l"),
        {"q": have - n, "l": lot_id},
    )
    _event(db, actor, lot_id, "transferred_out", qty=n, details={"to_lot_id": to_id})
    _event(db, actor, to_id, "transferred_in", qty=n, details={"from_lot_id": lot_id})
    return {
        "from": get_lot(db, actor, lot_id) if have - n > 0 else None,
        "to": get_lot(db, actor, to_id),
    }
