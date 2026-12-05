"""Fixed assets and depreciation (prototype "Inventory & Assets", Assets tab; `Inv.POL`,
`Inv.dep`, `Inv.fyCharge`, `assetDetail`, `addAsset`).

The depreciation policy follows the contract type of the asset's project, as the prototype:
EPC and general contractor straight-line (SLM), manufacturing written-down value (WDV),
with the prototype's useful life per asset class and a 5 % residual value. An asset may
carry its own method or life (an override). Financial years run April-March. Disposal books
a profit or loss against the net book value on the disposal date. Money is in paise.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.inventory import access
from app.platform.audit.public import record
from app.platform.projects.public import get as get_project

IST = ZoneInfo("Asia/Kolkata")
SALVAGE = 0.05
MANAGE = "inventory.assets.manage"
CLASSES = (
    "Plant & Machinery",
    "Construction Equipment",
    "Vehicles",
    "Computers & IT",
    "Furniture & Site Office",
    "Tools & Instruments",
    "Electrical Installations",
)


def _lives(*years: int) -> dict[str, int]:
    return dict(zip(CLASSES, years, strict=True))


@dataclass(frozen=True)
class Policy:
    name: str
    method: str
    basis: str
    life: dict[str, int]


# The prototype's three policies, word for word.
POLICIES = {
    "epc": Policy(
        "EPC contract",
        "SLM",
        "Straight-line over useful life, charged to the project. Site plant & equipment are"
        " depreciated per project-life policy; reusable formwork / scaffolding is amortised per"
        " use-cycle.",
        _lives(12, 9, 8, 3, 5, 5, 10),
    ),
    "gen": Policy(
        "General contractor",
        "SLM",
        "Straight-line over useful life with shorter lives for mobile site equipment; reusable"
        " shuttering and scaffolding amortised per use-cycle and charged to the running job.",
        _lives(10, 8, 8, 3, 5, 5, 10),
    ),
    "mfg": Policy(
        "Manufacturing unit",
        "WDV",
        "Written-down-value method by asset class at Schedule II useful lives (block-style);"
        " capital items are capitalised at purchase value incl. freight & installation.",
        _lives(15, 15, 8, 3, 10, 5, 10),
    ),
}
# Project business model -> policy. The prototype has no civil policy and falls back to EPC.
POLICY_OF_MODEL = {
    "epc": "epc",
    "civil_infrastructure": "epc",
    "manufacturing_capex": "mfg",
    "other": "gen",
}
STATUSES = ("in_use", "idle", "under_repair")
FIELDS = (
    "id, asset_no, name, asset_class, project_id, store_id, custodian, purchase_date,"
    " cost_paise, vendor_name, serial_no, hsn_code, warranty_till, method, life_years, status,"
    " disposed_on, sale_value_paise, created_by, created_at"
)


def today() -> date:
    return datetime.now(IST).date()


def policy_for(business_model: str | None) -> Policy:
    return POLICIES[POLICY_OF_MODEL.get(business_model or "", "epc")]


@dataclass(frozen=True)
class Terms:
    method: str
    life: int
    policy: str


def terms(a: dict[str, Any], business_model: str | None) -> Terms:
    p = policy_for(business_model)
    return Terms(
        a.get("method") or p.method, a.get("life_years") or p.life.get(a["asset_class"], 10), p.name
    )


def fy_of(d: date) -> int:
    return d.year if d.month >= 4 else d.year - 1


def fy_label(y: int) -> str:
    return f"FY {y}-{str(y + 1)[2:]}"


def depreciation(a: dict[str, Any], t: Terms, as_of: date) -> tuple[float, float, float]:
    """(accumulated, book value, rate % a year) on `as_of` — the prototype's `Inv.dep`."""
    cost = float(a["cost_paise"])
    disposed = a.get("disposed_on")
    end = disposed if disposed is not None and disposed < as_of else as_of
    years = max(0.0, (end - a["purchase_date"]).days / 365.25)
    salvage = cost * SALVAGE
    if t.method == "SLM":
        acc = min(cost - salvage, (cost - salvage) / t.life * years)
        rate = (1 - SALVAGE) * 100 / t.life
    else:
        r = 1 - SALVAGE ** (1 / t.life)
        acc = min(cost - salvage, cost * (1 - (1 - r) ** years))
        rate = r * 100
    return acc, cost - acc, rate


def fy_charge(a: dict[str, Any], t: Terms, y: int) -> float:
    start, end = date(y, 4, 1), date(y + 1, 3, 31)
    if a["purchase_date"] > end:
        return 0.0
    return max(0.0, depreciation(a, t, end)[0] - depreciation(a, t, start)[0])


def schedule(a: dict[str, Any], t: Terms, on: date) -> list[dict[str, Any]]:
    """The year-by-year schedule of `assetDetail`."""
    fy0, now_fy, cost = fy_of(a["purchase_date"]), fy_of(on), float(a["cost_paise"])
    opening, rows = cost, []
    for y in range(fy0, fy0 + min(t.life + 1, 12) + 1):
        charge = fy_charge(a, t, y)
        if y > now_fy + 6:
            break
        rows.append(
            {
                "year": y,
                "label": fy_label(y),
                "current": y == now_fy,
                "opening_paise": round(opening),
                "depreciation_paise": round(charge),
                "closing_paise": round(opening - charge),
            }
        )
        opening -= charge
        if opening <= cost * SALVAGE + 1 and charge < 1:
            break
    return rows


# -- reading --------------------------------------------------------------------------------


def _visible(db: Session, principal: Principal, row: Any) -> bool:
    if access.store_limited(db, principal):
        return row["store_id"] is not None and access.can_see(
            db, principal, row["store_id"], row["project_id"]
        )
    return access.can_see(db, principal, row["store_id"] or row["project_id"], row["project_id"])


def view(
    db: Session, row: Any, on: date | None = None, models: dict[Any, Any] | None = None
) -> dict[str, Any]:
    on = on or today()
    project = (models or {}).get(row["project_id"]) or get_project(db, row["project_id"])
    model = project.business_model if project else None
    a = dict(row)
    t = terms(a, model)
    acc, book, rate = depreciation(a, t, on)
    out = {
        **a,
        "project_code": project.code if project else None,
        "store_name": db.scalar(
            text("SELECT name FROM inventory_stores WHERE id = :s"), {"s": a["store_id"]}
        )
        if a["store_id"]
        else None,
        "policy": t.policy,
        "effective_method": t.method,
        "effective_life_years": t.life,
        "rate_pct": round(rate, 2),
        "accumulated_paise": round(acc),
        "book_value_paise": round(book),
        "this_fy_paise": round(fy_charge(a, t, fy_of(on))),
        "override": bool(a["method"] or a["life_years"]),
    }
    if a["disposed_on"] is not None:
        nbv = depreciation(a, t, a["disposed_on"])[1]
        out["profit_or_loss_paise"] = round((a["sale_value_paise"] or 0) - nbv)
    return out


def _row(db: Session, asset_id: uuid.UUID, lock: bool = False) -> Any:
    sql = f"SELECT {FIELDS} FROM inventory_assets WHERE id = :a"  # noqa: S608 - fixed columns
    return (
        db.execute(text(sql + (" FOR UPDATE" if lock else "")), {"a": asset_id}).mappings().first()
    )


def _visible_row(db: Session, principal: Principal, asset_id: uuid.UUID, lock: bool = False) -> Any:
    row = _row(db, asset_id, lock)
    if row is None or not _visible(db, principal, row):
        raise NotAvailable()
    return row


def list_assets(
    db: Session,
    principal: Principal,
    *,
    project_id: uuid.UUID | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """`status`: in_service (not disposed), in_use, idle, under_repair, disposed."""
    sql = f"SELECT {FIELDS} FROM inventory_assets"  # noqa: S608 - fixed columns
    params: dict[str, Any] = {}
    if project_id is not None:
        sql += " WHERE project_id = :p"
        params["p"] = project_id
    rows = db.execute(text(sql + " ORDER BY asset_no"), params).mappings().all()
    on, models = today(), {}
    out = []
    for r in rows:
        if not _visible(db, principal, r):
            continue
        if status == "in_service" and r["status"] == "disposed":
            continue
        if status not in (None, "in_service") and r["status"] != status:
            continue
        if r["project_id"] not in models:
            models[r["project_id"]] = get_project(db, r["project_id"])
        out.append(view(db, r, on, models))
    return out


def get_asset(db: Session, principal: Principal, asset_id: uuid.UUID) -> dict[str, Any]:
    row = _visible_row(db, principal, asset_id)
    out = view(db, row)
    project = get_project(db, row["project_id"])
    t = terms(dict(row), project.business_model if project else None)
    events = db.execute(
        text(
            "SELECT kind, details, created_by, created_at FROM inventory_asset_events"
            " WHERE asset_id = :a ORDER BY created_at DESC"
        ),
        {"a": asset_id},
    ).mappings()
    return {
        **out,
        "basis": policy_for(project.business_model if project else None).basis,
        "schedule": schedule(dict(row), t, today()),
        "history": [dict(e) for e in events],
    }


def policies() -> dict[str, Any]:
    return {
        "salvage_pct": SALVAGE * 100,
        "classes": list(CLASSES),
        "by_business_model": {
            model: {"name": p.name, "method": p.method, "basis": p.basis, "life_years": p.life}
            for model, key in POLICY_OF_MODEL.items()
            for p in [POLICIES[key]]
        },
    }


# -- writing --------------------------------------------------------------------------------


def _event(
    db: Session, actor: Principal, asset_id: uuid.UUID, kind: str, details: dict[str, Any]
) -> None:
    import json

    details = json.loads(json.dumps(details, default=str))
    db.execute(
        text(
            "INSERT INTO inventory_asset_events (id, org_id, asset_id, kind, details, created_by)"
            " VALUES (:id, :o, :a, :k, CAST(:d AS jsonb), :u)"
        ),
        {
            "id": uuid.uuid4(),
            "o": actor.org_id,
            "a": asset_id,
            "k": kind,
            "d": json.dumps(details, default=str),
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"inventory.asset_{kind}",
        actor_user_id=actor.user_id,
        subject_type="asset",
        subject_id=str(asset_id),
        data=details,
    )


def _place(db: Session, actor: Principal, project_id: uuid.UUID, store_id: uuid.UUID | None) -> Any:
    project = get_project(db, project_id)
    if project is None:
        raise NotAvailable()
    if store_id is not None:
        store = access.store_row(db, actor, store_id)
        if store["project_id"] != project_id:
            raise Conflict("that site belongs to another project")
    elif access.store_limited(db, actor):
        raise Conflict("pick one of your stores")
    elif not access.can_see(db, actor, project_id, project_id):
        raise NotAvailable()
    return project


def _next_no(db: Session, code: str) -> str:
    prefix = "AST-" + "".join(ch for ch in code.upper() if ch.isalnum())[:6] + "-"
    n = db.scalar(
        text("SELECT count(*) FROM inventory_assets WHERE asset_no LIKE :p"), {"p": prefix + "%"}
    )
    k = int(n or 0) + 1
    while db.scalar(
        text("SELECT 1 FROM inventory_assets WHERE asset_no = :n"), {"n": f"{prefix}{k:02d}"}
    ):
        k += 1
    return f"{prefix}{k:02d}"


def add_asset(
    db: Session,
    actor: Principal,
    *,
    name: str,
    asset_class: str,
    project_id: uuid.UUID,
    purchase_date: date,
    cost_paise: int,
    store_id: uuid.UUID | None = None,
    custodian: str | None = None,
    vendor_name: str | None = None,
    serial_no: str | None = None,
    hsn_code: str | None = None,
    warranty_till: date | None = None,
    method: str | None = None,
    life_years: int | None = None,
) -> dict[str, Any]:
    access.require(actor, MANAGE)
    project = _place(db, actor, project_id, store_id)
    name = (name or "").strip()
    if not name or cost_paise <= 0:
        raise Conflict("name and purchase value are required")
    if asset_class not in CLASSES:
        raise Conflict(f"class must be one of {list(CLASSES)}")
    if purchase_date > today():
        raise Conflict("the purchase date is in the future")
    serial = (serial_no or "").strip() or None
    if serial and db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM inventory_assets WHERE lower(serial_no) = lower(:s))"),
        {"s": serial},
    ):
        raise Conflict("that serial number is already in the register")
    asset_id, no = uuid.uuid4(), _next_no(db, project.code)
    db.execute(
        text(
            "INSERT INTO inventory_assets (id, org_id, asset_no, name, asset_class, project_id,"
            " store_id, custodian, purchase_date, cost_paise, vendor_name, serial_no, hsn_code,"
            " warranty_till, method, life_years, created_by) VALUES (:id, :o, :no, :n, :c, :p,"
            " :s, :cu, :d, :v, :vn, :sn, :h, :w, :m, :l, :u)"
        ),
        {
            "id": asset_id,
            "o": actor.org_id,
            "no": no,
            "n": name[:200],
            "c": asset_class,
            "p": project_id,
            "s": store_id,
            "cu": (custodian or "").strip()[:120] or "Site store",
            "d": purchase_date,
            "v": cost_paise,
            "vn": (vendor_name or "").strip()[:200] or None,
            "sn": serial,
            "h": "".join(ch for ch in (hsn_code or "") if ch.isdigit())[:8] or None,
            "w": warranty_till,
            "m": method,
            "l": life_years,
            "u": actor.user_id,
        },
    )
    _event(db, actor, asset_id, "added", {"asset_no": no, "cost_paise": cost_paise})
    return get_asset(db, actor, asset_id)


def _open(db: Session, actor: Principal, asset_id: uuid.UUID) -> Any:
    access.require(actor, MANAGE)
    row = _visible_row(db, actor, asset_id, lock=True)
    if row["status"] == "disposed":
        raise Conflict("this asset has been disposed")
    return row


def set_status(db: Session, actor: Principal, asset_id: uuid.UUID, status: str) -> dict[str, Any]:
    row = _open(db, actor, asset_id)
    if status not in STATUSES:
        raise Conflict(f"status must be one of {list(STATUSES)}")
    if status != row["status"]:
        db.execute(
            text("UPDATE inventory_assets SET status = :s WHERE id = :a"),
            {"s": status, "a": asset_id},
        )
        _event(db, actor, asset_id, "status", {"from": row["status"], "to": status})
    return get_asset(db, actor, asset_id)


def transfer(
    db: Session,
    actor: Principal,
    asset_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    store_id: uuid.UUID | None = None,
    custodian: str | None = None,
) -> dict[str, Any]:
    """Depreciation continues from the original purchase date; the receiving project's
    contract-type policy applies (prototype)."""
    row = _open(db, actor, asset_id)
    project = _place(db, actor, project_id, store_id)
    if project_id == row["project_id"] and store_id == row["store_id"]:
        raise Conflict("choose a different project or site")
    db.execute(
        text(
            "UPDATE inventory_assets SET project_id = :p, store_id = :s,"
            " custodian = coalesce(:c, custodian) WHERE id = :a"
        ),
        {
            "p": project_id,
            "s": store_id,
            "c": (custodian or "").strip()[:120] or None,
            "a": asset_id,
        },
    )
    _event(
        db,
        actor,
        asset_id,
        "transferred",
        {
            "from_project_id": str(row["project_id"]),
            "to_project": project.code,
            "to_store_id": str(store_id) if store_id else None,
        },
    )
    return get_asset(db, actor, asset_id)


def dispose(
    db: Session, actor: Principal, asset_id: uuid.UUID, *, disposed_on: date, sale_value_paise: int
) -> dict[str, Any]:
    row = _open(db, actor, asset_id)
    if disposed_on < row["purchase_date"] or disposed_on > today():
        raise Conflict("enter a valid disposal date")
    if sale_value_paise < 0:
        raise Conflict("the sale value cannot be below zero")
    db.execute(
        text(
            "UPDATE inventory_assets SET status = 'disposed', disposed_on = :d,"
            " sale_value_paise = :v WHERE id = :a"
        ),
        {"d": disposed_on, "v": sale_value_paise, "a": asset_id},
    )
    after = get_asset(db, actor, asset_id)
    _event(
        db,
        actor,
        asset_id,
        "disposed",
        {
            "disposed_on": disposed_on,
            "sale_value_paise": sale_value_paise,
            "profit_or_loss_paise": after["profit_or_loss_paise"],
        },
    )
    return get_asset(db, actor, asset_id)
