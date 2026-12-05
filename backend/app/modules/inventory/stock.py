"""Stock (prototype "Inventory & Assets", Stock tab; `Inv.move`, `Inv.addRow`, `Inv.avail`).

Stock is held per store and item. The item row keeps the balance and the weighted average
rate; every movement is an append-only ledger line with the balance after it. Rules from the
prototype: a quantity is always more than zero, nothing is issued or transferred beyond what
is on hand, a transfer goes to a different store, a count difference needs a reason, and a
receipt re-averages the rate. A receipt from another module (GRN, site purchase) is counted
once per event (BR-405).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.inventory import access
from app.modules.materials.public import get_item as get_material
from app.platform.audit.public import record
from app.platform.projects.public import get as get_project

IST = ZoneInfo("Asia/Kolkata")
Q3 = Decimal("0.001")
MOVE = "inventory.stock.move"
ITEM_FIELDS = (
    "i.id, i.store_id, s.name AS store_name, s.project_id, i.item_code, i.material_item_id,"
    " i.description, i.uom, i.hsn_code, i.rate_paise, i.min_qty, i.qty, i.last_moved_on"
)
KINDS = ("opening", "receipt", "issue", "return", "transfer_out", "transfer_in", "adjust")


def today() -> date:
    return datetime.now(IST).date()


def status_of(qty: Decimal, min_qty: Decimal) -> str:
    """The prototype's `Inv.stockStatus`."""
    if qty <= 0:
        return "out_of_stock"
    if qty < min_qty:
        return "low"
    if min_qty > 0 and qty > min_qty * 8:
        return "excess"
    return "ok"


def _qty(value: Decimal | int | str, what: str = "quantity") -> Decimal:
    q = Decimal(str(value)).quantize(Q3, rounding=ROUND_HALF_UP)
    if q <= 0:
        raise Conflict(f"the {what} must be more than zero")
    return q


def _view(db: Session, row: Any) -> dict[str, Any]:
    qty, min_qty = Decimal(row["qty"]), Decimal(row["min_qty"])
    project = get_project(db, row["project_id"])
    return {
        **dict(row),
        "qty": str(qty),
        "min_qty": str(min_qty),
        "value_paise": int((qty * row["rate_paise"]).to_integral_value(ROUND_HALF_UP)),
        "status": status_of(qty, min_qty),
        "project_code": project.code if project else None,
    }


def _item(db: Session, item_id: uuid.UUID, *, lock: bool = False) -> Any:
    sql = (
        f"SELECT {ITEM_FIELDS} FROM inventory_stock_items i"  # noqa: S608 - fixed columns
        " JOIN inventory_stores s ON s.id = i.store_id WHERE i.id = :i"
    )
    if lock:
        sql += " FOR UPDATE OF i"
    return db.execute(text(sql), {"i": item_id}).mappings().first()


def _visible_item(db: Session, principal: Principal, item_id: uuid.UUID, lock: bool = False) -> Any:
    row = _item(db, item_id, lock=lock)
    if row is None or not access.can_see(db, principal, row["store_id"], row["project_id"]):
        raise NotAvailable()
    return row


def _active_store(db: Session, principal: Principal, store_id: uuid.UUID) -> dict[str, Any]:
    store = access.store_row(db, principal, store_id)
    if not store["active"]:
        raise Conflict("this store is closed")
    return store


def _post(
    db: Session,
    org_id: uuid.UUID,
    item: Any,
    *,
    kind: str,
    qty: Decimal,
    rate_paise: int,
    by: uuid.UUID | None,
    party: str | None = None,
    reference: str | None = None,
    note: str | None = None,
    transfer_id: uuid.UUID | None = None,
    source: tuple[str, str] | None = None,
    new_rate: int | None = None,
) -> Decimal:
    """Write one ledger line and the new balance. `qty` is signed."""
    balance = Decimal(item["qty"]) + qty
    if balance < 0:
        raise Conflict(f"only {Decimal(item['qty'])} {item['uom']} is on hand")
    on = today()
    db.execute(
        text(
            "INSERT INTO inventory_stock_moves (id, org_id, stock_item_id, kind, qty, rate_paise,"
            " balance_after, party, reference, note, transfer_id, source_module,"
            " source_event_id, moved_on, created_by) VALUES (:id, :o, :i, :k, :q, :r, :b, :pa,"
            " :re, :n, :t, :sm, :se, :on, :u)"
        ),
        {
            "id": uuid.uuid4(),
            "o": org_id,
            "i": item["id"],
            "k": kind,
            "q": qty,
            "r": rate_paise,
            "b": balance,
            "pa": (party or None) and party[:160],
            "re": (reference or None) and reference[:160],
            "n": (note or None) and note[:500],
            "t": transfer_id,
            "sm": source[0] if source else None,
            "se": source[1] if source else None,
            "on": on,
            "u": by,
        },
    )
    db.execute(
        text(
            "UPDATE inventory_stock_items SET qty = :b, last_moved_on = :on,"
            " rate_paise = :r WHERE id = :i"
        ),
        {
            "b": balance,
            "on": on,
            "r": new_rate if new_rate is not None else item["rate_paise"],
            "i": item["id"],
        },
    )
    return balance


def _averaged(item: Any, qty: Decimal, rate_paise: int) -> int:
    """The prototype's re-averaging on receipt: (old value + new value) / new quantity."""
    on_hand = Decimal(item["qty"])
    total = on_hand + qty
    if total <= 0:
        return rate_paise
    value = on_hand * item["rate_paise"] + qty * rate_paise
    return int((value / total).to_integral_value(ROUND_HALF_UP))


def _row_for(
    db: Session,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    *,
    item_code: str,
    description: str,
    uom: str,
    hsn_code: str | None,
    rate_paise: int,
    min_qty: Decimal,
    material_item_id: uuid.UUID | None,
    by: uuid.UUID | None,
) -> Any:
    """The store's row for an item, made if it is not there yet (`Inv.addRow`)."""
    found = db.scalar(
        text("SELECT id FROM inventory_stock_items WHERE store_id = :s AND item_code = :c"),
        {"s": store_id, "c": item_code},
    )
    if found is None:
        found = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO inventory_stock_items (id, org_id, store_id, item_code,"
                " material_item_id, description, uom, hsn_code, rate_paise, min_qty,"
                " created_by) VALUES (:id, :o, :s, :c, :m, :d, :u, :h, :r, :min, :by)"
            ),
            {
                "id": found,
                "o": org_id,
                "s": store_id,
                "c": item_code,
                "m": material_item_id,
                "d": description[:300],
                "u": uom[:16],
                "h": hsn_code,
                "r": rate_paise,
                "min": min_qty,
                "by": by,
            },
        )
    return _item(db, found, lock=True)


def _next_consumable_code(db: Session) -> str:
    n = db.scalar(
        text(
            "SELECT coalesce(max(substring(item_code FROM 5)::int), 100) FROM"
            " inventory_stock_items WHERE item_code ~ '^CON-[0-9]{1,6}$'"
        )
    )
    return f"CON-{int(n or 100) + 1}"


# -- reading --------------------------------------------------------------------------------


def list_items(
    db: Session,
    principal: Principal,
    *,
    store_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    status: str | None = None,
    q: str | None = None,
) -> list[dict[str, Any]]:
    allowed = access.visible_store_ids(db, principal)
    where: list[str] = ["TRUE"]
    params: dict[str, Any] = {}
    if store_id is not None:
        where.append("i.store_id = :s")
        params["s"] = store_id
    if project_id is not None:
        where.append("s.project_id = :p")
        params["p"] = project_id
    if q:
        where.append("(i.item_code ILIKE :q OR i.description ILIKE :q)")
        params["q"] = f"%{q}%"
    rows = db.execute(
        text(
            f"SELECT {ITEM_FIELDS} FROM inventory_stock_items i"  # noqa: S608
            " JOIN inventory_stores s ON s.id = i.store_id WHERE "
            + " AND ".join(where)
            + " ORDER BY i.item_code, s.name"
        ),
        params,
    ).mappings()
    out = [_view(db, r) for r in rows if allowed is None or r["store_id"] in allowed]
    return [x for x in out if status is None or x["status"] == status]


def get_item(db: Session, principal: Principal, item_id: uuid.UUID) -> dict[str, Any]:
    row = _visible_item(db, principal, item_id)
    moves = db.execute(
        text(
            "SELECT moved_on, kind, qty, rate_paise, balance_after, party, reference, note,"
            " created_by, created_at FROM inventory_stock_moves WHERE stock_item_id = :i"
            " ORDER BY created_at DESC LIMIT 12"
        ),
        {"i": item_id},
    ).mappings()
    return {
        **_view(db, row),
        "recent_moves": [
            {**dict(m), "qty": str(m["qty"]), "balance_after": str(m["balance_after"])}
            for m in moves
        ],
        "surplus_elsewhere": surplus_elsewhere(db, row["item_code"], row["project_id"]),
    }


def surplus_elsewhere(db: Session, item_code: str, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """The same item above its minimum level on other projects (`Inv.avail().others`):
    "consider a transfer" instead of buying new."""
    rows = db.execute(
        text(
            "SELECT s.id AS store_id, s.name AS store_name, s.project_id, i.qty - i.min_qty AS"
            " spare, i.uom FROM inventory_stock_items i JOIN inventory_stores s"
            " ON s.id = i.store_id WHERE i.item_code = :c AND s.project_id <> :p"
            " AND i.qty > i.min_qty ORDER BY spare DESC"
        ),
        {"c": item_code, "p": project_id},
    ).mappings()
    out = []
    for r in rows:
        project = get_project(db, r["project_id"])
        out.append(
            {
                "store_id": r["store_id"],
                "store_name": r["store_name"],
                "project_code": project.code if project else None,
                "spare_qty": str(Decimal(r["spare"])),
                "uom": r["uom"],
            }
        )
    return out


def ledger(
    db: Session,
    principal: Principal,
    *,
    store_id: uuid.UUID | None = None,
    item_code: str | None = None,
    kind: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """The stock movement ledger (prototype report "Stock movement ledger")."""
    allowed = access.visible_store_ids(db, principal)
    where: list[str] = ["TRUE"]
    params: dict[str, Any] = {"n": max(1, min(limit, 1000))}
    for cond, key, value in (
        ("i.store_id = :s", "s", store_id),
        ("i.item_code = :c", "c", item_code),
        ("m.kind = :k", "k", kind),
        ("m.moved_on >= :f", "f", date_from),
        ("m.moved_on <= :t", "t", date_to),
    ):
        if value is not None:
            where.append(cond)
            params[key] = value
    rows = db.execute(
        text(
            "SELECT m.id, m.moved_on, m.kind, m.qty, m.rate_paise, m.balance_after, m.party,"  # noqa: S608
            " m.reference, m.note, m.source_module, m.created_by, i.store_id, s.name AS"
            " store_name, s.project_id, i.item_code, i.description, i.uom"
            " FROM inventory_stock_moves m JOIN inventory_stock_items i ON i.id = m.stock_item_id"
            " JOIN inventory_stores s ON s.id = i.store_id WHERE "
            + " AND ".join(where)
            + " ORDER BY m.created_at DESC LIMIT :n"
        ),
        params,
    ).mappings()
    return [
        {**dict(r), "qty": str(r["qty"]), "balance_after": str(r["balance_after"])}
        for r in rows
        if allowed is None or r["store_id"] in allowed
    ]


# -- writing --------------------------------------------------------------------------------


def add_item(
    db: Session,
    actor: Principal,
    *,
    store_id: uuid.UUID,
    material_item_id: uuid.UUID | None = None,
    item_code: str | None = None,
    description: str | None = None,
    uom: str | None = None,
    hsn_code: str | None = None,
    rate_paise: int,
    min_qty: Decimal = Decimal(0),
    opening_qty: Decimal = Decimal(0),
) -> dict[str, Any]:
    """Add a store item (from Material Master, or a new consumable) with its opening stock."""
    access.require(actor, MOVE)
    _active_store(db, actor, store_id)
    if rate_paise <= 0:
        raise Conflict("the rate must be more than zero")
    if material_item_id is not None:
        try:
            material = get_material(db, material_item_id)
        except LookupError as exc:
            raise Conflict("that material is not in Material Master") from exc
        item_code = material["item_code"]
        description = material["description"]
        uom = uom or material["uom"]
        hsn_code = hsn_code or material.get("hsn_code")
    description = (description or "").strip()
    if not description:
        raise Conflict("pick a material or describe the new consumable")
    code = (item_code or "").strip().upper() or _next_consumable_code(db)
    if db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM inventory_stock_items"
            " WHERE store_id = :s AND item_code = :c)"
        ),
        {"s": store_id, "c": code},
    ):
        raise Conflict(f"{code} is already held in this store")
    hsn = "".join(ch for ch in (hsn_code or "") if ch.isdigit())[:8] or None
    row = _row_for(
        db,
        actor.org_id,
        store_id,
        item_code=code[:40],
        description=description,
        uom=(uom or "Nos").strip() or "Nos",
        hsn_code=hsn,
        rate_paise=rate_paise,
        min_qty=Decimal(str(min_qty)).quantize(Q3) if min_qty else Decimal(0),
        material_item_id=material_item_id,
        by=actor.user_id,
    )
    if opening_qty and Decimal(str(opening_qty)) > 0:
        _post(
            db,
            actor.org_id,
            row,
            kind="opening",
            qty=_qty(opening_qty),
            rate_paise=rate_paise,
            by=actor.user_id,
            reference="Opening stock",
        )
    record(
        db,
        org_id=actor.org_id,
        action="inventory.stock_item_added",
        actor_user_id=actor.user_id,
        subject_type="stock_item",
        subject_id=str(row["id"]),
        data={"item_code": code, "store_id": str(store_id), "opening_qty": str(opening_qty)},
    )
    return get_item(db, actor, row["id"])


def issue_or_return(
    db: Session,
    actor: Principal,
    item_id: uuid.UUID,
    *,
    kind: str,
    qty: Decimal,
    party: str,
    reference: str | None = None,
) -> dict[str, Any]:
    """Issue to a department / work, or take back a return (prototype `stockMove`)."""
    access.require(actor, MOVE)
    row = _visible_item(db, actor, item_id, lock=True)
    _active_store(db, actor, row["store_id"])
    if not (party or "").strip():
        who = "issued to" if kind == "issue" else "returned from"
        raise Conflict(f"say who it is {who}")
    q = _qty(qty)
    _post(
        db,
        actor.org_id,
        row,
        kind=kind,
        qty=-q if kind == "issue" else q,
        rate_paise=row["rate_paise"],
        by=actor.user_id,
        party=party.strip(),
        reference=reference,
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"inventory.stock_{'issued' if kind == 'issue' else 'returned'}",
        actor_user_id=actor.user_id,
        subject_type="stock_item",
        subject_id=str(item_id),
        data={"qty": str(q), "party": party.strip()},
    )
    return get_item(db, actor, item_id)


def transfer(
    db: Session,
    actor: Principal,
    item_id: uuid.UUID,
    *,
    to_store_id: uuid.UUID,
    qty: Decimal,
    note: str | None = None,
) -> dict[str, Any]:
    """Move surplus to another store or project instead of buying new (`stockTransfer`)."""
    access.require(actor, MOVE)
    row = _visible_item(db, actor, item_id, lock=True)
    _active_store(db, actor, row["store_id"])
    if to_store_id == row["store_id"]:
        raise Conflict("choose a different store")
    target = _active_store(db, actor, to_store_id)
    q = _qty(qty)
    if q > Decimal(row["qty"]):
        raise Conflict(f"only {Decimal(row['qty'])} {row['uom']} is on hand")
    transfer_id = uuid.uuid4()
    ref = f"TRF-{str(transfer_id)[:8].upper()}"
    to_project = get_project(db, target["project_id"])
    _post(
        db,
        actor.org_id,
        row,
        kind="transfer_out",
        qty=-q,
        rate_paise=row["rate_paise"],
        by=actor.user_id,
        reference=ref,
        note=note,
        transfer_id=transfer_id,
        party=f"To {to_project.code if to_project else ''} / {target['name']}",
    )
    dest = _row_for(
        db,
        actor.org_id,
        to_store_id,
        item_code=row["item_code"],
        description=row["description"],
        uom=row["uom"],
        hsn_code=row["hsn_code"],
        rate_paise=row["rate_paise"],
        min_qty=Decimal(row["min_qty"]),
        material_item_id=row["material_item_id"],
        by=actor.user_id,
    )
    from_project = get_project(db, row["project_id"])
    _post(
        db,
        actor.org_id,
        dest,
        kind="transfer_in",
        qty=q,
        rate_paise=row["rate_paise"],
        by=actor.user_id,
        reference=ref,
        note=note,
        transfer_id=transfer_id,
        party=f"From {from_project.code if from_project else ''} / {row['store_name']}",
        new_rate=_averaged(dest, q, row["rate_paise"]),
    )
    record(
        db,
        org_id=actor.org_id,
        action="inventory.stock_transferred",
        actor_user_id=actor.user_id,
        subject_type="stock_item",
        subject_id=str(item_id),
        data={"qty": str(q), "to_store_id": str(to_store_id), "reference": ref},
    )
    return {
        "reference": ref,
        "from": get_item(db, actor, item_id),
        "to": get_item(db, actor, dest["id"]),
    }


def count(
    db: Session,
    actor: Principal,
    item_id: uuid.UUID,
    *,
    counted_qty: Decimal,
    min_qty: Decimal | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Physical count: the difference is posted as an adjustment, with a reason
    (`stockAdjust`). The minimum level can be set at the same time."""
    access.require(actor, MOVE)
    row = _visible_item(db, actor, item_id, lock=True)
    _active_store(db, actor, row["store_id"])
    counted = Decimal(str(counted_qty)).quantize(Q3, rounding=ROUND_HALF_UP)
    if counted < 0:
        raise Conflict("enter a valid count")
    diff = counted - Decimal(row["qty"])
    if diff != 0 and not (reason or "").strip():
        raise Conflict("a reason is required for the difference")
    if min_qty is not None:
        if min_qty < 0:
            raise Conflict("the minimum level cannot be below zero")
        db.execute(
            text("UPDATE inventory_stock_items SET min_qty = :m WHERE id = :i"),
            {"m": Decimal(str(min_qty)).quantize(Q3), "i": item_id},
        )
    if diff != 0:
        _post(
            db,
            actor.org_id,
            row,
            kind="adjust",
            qty=diff,
            rate_paise=row["rate_paise"],
            by=actor.user_id,
            reference="Stock count",
            note=(reason or "").strip(),
        )
    record(
        db,
        org_id=actor.org_id,
        action="inventory.stock_counted",
        actor_user_id=actor.user_id,
        subject_type="stock_item",
        subject_id=str(item_id),
        data={"difference": str(diff), "reason": (reason or "").strip() or None},
    )
    return get_item(db, actor, item_id)


def receive(
    db: Session,
    *,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    item_code: str,
    description: str,
    uom: str,
    qty: Decimal,
    rate_paise: int,
    source_module: str,
    source_event_id: str,
    hsn_code: str | None = None,
    material_item_id: uuid.UUID | None = None,
    reference: str | None = None,
    by: uuid.UUID | None = None,
) -> bool:
    """Stock in from a goods receipt or a site purchase, once per `source_event_id`
    (BR-405). Returns False when that event was already counted. Runs in the caller's
    transaction and tenant context."""
    if db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM inventory_stock_moves WHERE source_module = :m"
            " AND source_event_id = :e)"
        ),
        {"m": source_module, "e": source_event_id},
    ):
        return False
    if db.scalar(text("SELECT id FROM inventory_stores WHERE id = :s"), {"s": store_id}) is None:
        raise NotAvailable()
    q = _qty(qty)
    row = _row_for(
        db,
        org_id,
        store_id,
        item_code=item_code.strip().upper()[:40],
        description=description,
        uom=uom,
        hsn_code=hsn_code,
        rate_paise=rate_paise,
        min_qty=Decimal(0),
        material_item_id=material_item_id,
        by=by,
    )
    _post(
        db,
        org_id,
        row,
        kind="receipt",
        qty=q,
        rate_paise=rate_paise,
        by=by,
        reference=reference,
        source=(source_module, source_event_id),
        new_rate=_averaged(row, q, rate_paise),
    )
    return True
