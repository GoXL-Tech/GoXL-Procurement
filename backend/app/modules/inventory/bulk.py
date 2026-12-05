"""Bulk upload of store items with opening stock, fixed assets, or reusable lots
(prototype `bulkInv`). Excel or CSV; every row is checked (project, store / site, rates,
dates, duplicates, serial numbers) and shown in a preview; on confirm the valid rows are
imported and the rejected ones are listed with their reason, as the prototype does.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal
from app.core.sheets import InvalidSheet, read_table
from app.modules.inventory import access, assets, reusable, stock
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, store
from app.platform.projects.public import get as get_project

KINDS = {
    "stock": stock.MOVE,
    "assets": assets.MANAGE,
    "reuse": assets.MANAGE,
}
# The prototype's column names (`BA`), compared without spaces, case or punctuation.
ALIASES = {
    "prj": ("project", "projectcode"),
    "site": ("store", "site", "location", "storelocation"),
    "it": ("itemcode", "code"),
    "ds": ("description", "item", "material", "name", "assetname", "asset"),
    "uom": ("uom", "unit"),
    "hsn": ("hsn", "hsncode"),
    "rate": ("rate", "avgrate", "unitrate", "unitcost", "costperunit"),
    "min": ("min", "minlevel", "minimumlevel", "reorderlevel"),
    "qty": ("openingqty", "qty", "quantity", "openingstock", "onhand"),
    "cls": ("class", "assetclass", "category"),
    "dt": ("purchasedate", "date", "dateofpurchase"),
    "cost": ("purchasevalue", "cost", "value", "purchasecost", "amount"),
    "cu": ("custodian", "custody", "department"),
    "sn": ("serial", "serialno", "serialnumber"),
    "md": ("method", "depreciationmethod"),
    "life": ("life", "usefullife"),
    "cyc": ("cycles", "plannedcycles", "maxuses", "reusecycles"),
    "used": ("cyclesused", "uses"),
}
TEMPLATES = {
    "stock": "Project,Store,Item Code,Description,UoM,HSN,Rate,Min Level,Opening Qty\n"
    "EPC-001,Main store,,Safety shoes - size 9,Pair,6403,640,20,60\n",
    "assets": "Project,Site,Asset Name,Class,Purchase Date,Purchase Value,Custodian,Serial No,"
    "HSN,Method\nEPC-001,Main store,Plate compactor 90 kg,Construction Equipment,2026-05-10,"
    "185000,Civil dept,PC-123456,8430,\n",
    "reuse": "Project,Site,Material,UoM,Quantity,Unit Cost,Planned Cycles,Cycles Used,HSN\n"
    "EPC-001,Main store,Adjustable steel props 3.5 m,Nos,350,780,100,0,7308\n",
}
EXCEL_EPOCH = date(1899, 12, 30)


def _norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _get(row: dict[str, str], key: str) -> str:
    for name in ALIASES[key]:
        value = row.get(name, "").strip()
        if value:
            return value
    return ""


def _num(value: str) -> Decimal:
    v = re.sub(r"[,₹\s]", "", value or "")
    if not v:
        return Decimal(0)
    try:
        n = Decimal(v)
    except InvalidOperation:
        return Decimal(-1)
    return n if n.is_finite() else Decimal(-1)


def _date(value: str) -> date | None:
    v = (value or "").strip()
    if not v:
        return None
    if re.fullmatch(r"\d{4,5}(\.0+)?", v):
        return EXCEL_EPOCH + timedelta(days=int(float(v)))
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", v)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", v)
    if m:
        y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        try:
            return date(y, int(m[2]), int(m[1]))
        except ValueError:
            return None
    for fmt in ("%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def _paise(rupees: Decimal) -> int:
    return int((rupees * 100).to_integral_value())


def _check(
    db: Session, actor: Principal, kind: str, table: list[dict[str, str]]
) -> list[dict[str, Any]]:
    stores: dict[Any, list[Any]] = {}
    for r in db.execute(
        text("SELECT id, project_id, name FROM inventory_stores WHERE active")
    ).all():
        stores.setdefault(r.project_id, []).append(r)
    # Projects are found through their active stores; whether this person may act there
    # is checked per store below (store roles are not on the project team).
    projects = {}
    for pid in stores:
        info = get_project(db, pid)
        if info is not None:
            projects[info.code.upper()] = info
    on, seen, out = stock.today(), set(), []
    for n, raw in enumerate(table, start=2):
        row = {_norm(k): v for k, v in raw.items()}
        x: dict[str, Any] = {k: _get(row, k) for k in ALIASES}
        if not x["prj"] and not x["ds"] and not x["it"]:
            continue
        x["row"], err = n, ""
        project = projects.get(x["prj"].upper())
        if project is None:
            err = f"Unknown project {x['prj'] or '(blank)'}"
        site = None
        if project is not None:
            choices = stores.get(project.id, [])
            if not x["site"]:
                site = next(
                    (s for s in choices if "store" in s.name.lower()),
                    choices[0] if choices else None,
                )
            else:
                site = next((s for s in choices if s.name.lower() == x["site"].lower()), None)
            if site is None:
                err = f'Unknown site / store "{x["site"]}" for {project.code}'
            elif not access.can_see(db, actor, site.id, project.id):
                err = "Your login is restricted to other sites"
        hsn = re.sub(r"\D", "", x["hsn"])[:8] or None
        if not err and kind == "stock":
            rate, qty, mn = _num(x["rate"]), _num(x["qty"]), _num(x["min"])
            code = x["it"].upper()
            if not x["ds"]:
                err = f"Item code {code} needs a description" if code else "Description missing"
            elif rate <= 0:
                err = "Rate missing"
            elif qty < 0 or mn < 0:
                err = "Quantity invalid"
            key = (str(site.id) if site else "", code or x["ds"].lower())
            if not err and key in seen:
                err = "Duplicate line in file"
            seen.add(key)
            x.update(
                code=code or None, rate_paise=_paise(rate) if rate > 0 else 0, qty_d=qty, min_d=mn
            )
        if not err and kind == "assets":
            cost, when = _num(x["cost"]), _date(x["dt"])
            if not x["ds"]:
                err = "Asset name missing"
            elif cost <= 0:
                err = "Purchase value missing"
            elif when is None:
                err = "Purchase date missing / unreadable"
            elif when > on:
                err = "Purchase date is in the future"
            elif x["md"].upper() not in ("", "SLM", "WDV"):
                err = "Method must be SLM or WDV"
            cls = x["cls"].lower()
            match = next((c for c in assets.CLASSES if c.lower() == cls), None) or next(
                (c for c in assets.CLASSES if cls and c.lower().startswith(cls.split(" ")[0])), None
            )
            if not err and x["sn"]:
                if x["sn"].lower() in seen or db.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM inventory_assets WHERE lower(serial_no) = :s)"
                    ),
                    {"s": x["sn"].lower()},
                ):
                    err = "Serial no. already in register"
                seen.add(x["sn"].lower())
            life = _num(x["life"])
            x.update(
                cls=match or "Plant & Machinery",
                cost_paise=_paise(cost) if cost > 0 else 0,
                when=when,
                md=x["md"].upper() or None,
                life=int(life) if 0 < life <= 60 else None,
            )
        if not err and kind == "reuse":
            qty, rate, cyc, used = _num(x["qty"]), _num(x["rate"]), _num(x["cyc"]), _num(x["used"])
            if not x["ds"]:
                err = "Material missing"
            elif qty <= 0:
                err = "Quantity missing"
            elif rate <= 0:
                err = "Unit cost missing"
            elif cyc <= 0:
                err = "Planned reuse cycles missing"
            elif used < 0 or used > cyc:
                err = "Cycles used exceeds planned cycles"
            x.update(
                qty_d=qty, rate_paise=_paise(rate) if rate > 0 else 0, cyc=int(cyc), used=int(used)
            )
        x.update(project=project, site=site, hsn=hsn, error=err or None, ok=not err)
        out.append(x)
    return out


def _preview(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "rows_read": len(rows),
        "valid": sum(1 for r in rows if r["ok"]),
        "rejected": [{"row": r["row"], "error": r["error"]} for r in rows if not r["ok"]][:300],
        "preview": [
            {
                "row": r["row"],
                "project_code": r["project"].code if r["project"] else None,
                "store": r["site"].name if r["site"] else None,
                "description": r["ds"],
                "ok": r["ok"],
            }
            for r in rows[:20]
        ],
    }


def upload(
    db: Session,
    actor: Principal,
    *,
    kind: str,
    filename: str,
    data: bytes,
    confirm: bool = False,
) -> dict[str, Any]:
    access.require(actor, KINDS[kind])
    try:
        table = read_table(data, filename)
    except InvalidSheet as exc:
        raise Conflict(str(exc)) from exc
    rows = _check(db, actor, kind, table)
    result = {**_preview(rows), "saved": False}
    if not confirm:
        return result
    good = [r for r in rows if r["ok"]]
    if not good:
        raise Conflict("no valid rows to import")
    try:
        doc = store(
            db,
            org_id=actor.org_id,
            owner_module="inventory",
            purpose="inventory_upload",
            filename=filename,
            data=data,
            subject=None,
            uploaded_by=actor.user_id,
        )
    except InvalidDocument as exc:
        raise Conflict(str(exc)) from exc
    added = updated = 0
    for r in good:
        if kind == "stock":
            code = r["code"]
            existing = (
                db.execute(
                    text(
                        "SELECT id FROM inventory_stock_items"
                        " WHERE store_id = :s AND item_code = :c"
                    ),
                    {"s": r["site"].id, "c": code},
                ).scalar()
                if code
                else None
            )
            if existing is None:
                item = stock.add_item(
                    db,
                    actor,
                    store_id=r["site"].id,
                    item_code=code,
                    description=r["ds"],
                    uom=r["uom"] or "Nos",
                    hsn_code=r["hsn"],
                    rate_paise=r["rate_paise"],
                    min_qty=r["min_d"],
                    opening_qty=r["qty_d"],
                )
                added += 1
            else:
                db.execute(
                    text(
                        "UPDATE inventory_stock_items SET rate_paise = :r,"
                        " min_qty = CASE WHEN :m > 0 THEN :m ELSE min_qty END WHERE id = :i"
                    ),
                    {"r": r["rate_paise"], "m": r["min_d"], "i": existing},
                )
                if r["qty_d"] > 0:
                    item = stock._item(db, existing, lock=True)
                    stock._post(
                        db,
                        actor.org_id,
                        item,
                        kind="opening",
                        qty=r["qty_d"],
                        rate_paise=r["rate_paise"],
                        by=actor.user_id,
                        reference="Bulk upload",
                        note="Opening / uploaded stock",
                        new_rate=stock._averaged(item, r["qty_d"], r["rate_paise"]),
                    )
                updated += 1
        elif kind == "assets":
            assets.add_asset(
                db,
                actor,
                name=r["ds"],
                asset_class=r["cls"],
                project_id=r["project"].id,
                store_id=r["site"].id,
                purchase_date=r["when"],
                cost_paise=r["cost_paise"],
                custodian=r["cu"],
                serial_no=r["sn"] or None,
                hsn_code=r["hsn"],
                method=r["md"],
                life_years=r["life"],
            )
            added += 1
        else:
            lot = reusable.add_lot(
                db,
                actor,
                name=r["ds"],
                project_id=r["project"].id,
                store_id=r["site"].id,
                qty=r["qty_d"],
                uom=r["uom"] or "Nos",
                unit_cost_paise=r["rate_paise"],
                max_uses=r["cyc"],
                hsn_code=r["hsn"],
            )
            if r["used"]:
                db.execute(
                    text(
                        "UPDATE inventory_reusable_lots SET uses = :u, status = CASE WHEN :u >="
                        " max_uses THEN 'fully_amortised' ELSE status END WHERE id = :l"
                    ),
                    {"u": r["used"], "l": lot["id"]},
                )
            added += 1
    record(
        db,
        org_id=actor.org_id,
        action="inventory.bulk_uploaded",
        actor_user_id=actor.user_id,
        subject_type="inventory_upload",
        subject_id=str(doc.id),
        data={
            "kind": kind,
            "added": added,
            "updated": updated,
            "rejected": len(rows) - len(good),
            "sha256": hashlib.sha256(data).hexdigest(),
        },
    )
    return {**result, "saved": True, "added": added, "updated": updated}
