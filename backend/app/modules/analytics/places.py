"""Department Views (screen 9): a project by its departments, and by its stores.

Both are read from the records each time. A department's figures come from its requisitions
and from the orders that answer them; a store's from what was asked for it, ordered for it,
received in it and held in it. Every part needs the permission of its own screen; a part that
is not there is None, which the screen shows as a dash and never as a nought.

A person limited to certain departments, and a department head, sees only those; a store
manager or in-charge sees only their own stores.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.core.money import split
from app.core.principal import Principal
from app.modules.analytics import service
from app.modules.analytics.desk import AWAITING_APPROVAL, Desk
from app.platform.access.public import limited_to, user_roles
from app.platform.identity.public import tenant_users

KINDS = ("material", "service", "small_store")
IN_APPROVAL = (AWAITING_APPROVAL, "pending_approval")  # of the request, and of its award
BOUGHT = ("po_issued", "delivered")
STOCK_ROWS = 12
REQUEST_ROWS = 8
Rows = list[dict[str, Any]]


def own_departments(
    db: Session, actor: Principal, project_ids: list[str], roles: set[str] | None = None
) -> set[str] | None:
    """The departments this person is kept to. None: every department."""
    only = limited_to(db, actor, "department")
    if only is None and (roles or user_roles(db, actor.user_id)) <= {"department_head"}:
        only = {
            d.id
            for pid in project_ids
            for d in service._call("departments", db, uuid.UUID(pid)) or ()
            if d.head_user_id == actor.user_id
        }
    return None if only is None else {str(i) for i in only}


def _project(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    for p in service._projects(db, actor):
        if str(p["id"]) == str(project_id):
            return p
    raise NotAvailable()


def _desk(db: Session, actor: Principal, project: dict[str, Any], *, for_store: bool) -> Desk:
    def ask(name: str, *args: Any, **kwargs: Any) -> Any:
        if for_store and name == "requisition_list":
            name = "store_requests"
        return service._call(name, *args, **kwargs)

    pid = str(project["id"])
    return Desk(db, actor, ask, codes={pid: project["code"]}, project_id=pid)


def _names(db: Session) -> dict[str, str]:
    return {str(u["user_id"]): str(u["full_name"]) for u in tenant_users(db)}


def _stores(db: Session, actor: Principal, project_id: uuid.UUID) -> Rows | None:
    rows = service._call("store_list", db, actor, project_id=project_id)
    return None if rows is None else [s for s in rows if s["active"]]


def _store(row: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "manager": names.get(str(row["manager_user_id"])),
        "in_charge": names.get(str(row["in_charge_user_id"])),
    }


def _store_of(stores: Rows) -> Any:
    """Which store a requisition is for. Older ones say it only in words."""
    by_name = {s["name"].strip().lower(): str(s["id"]) for s in stores}

    def of(request: dict[str, Any]) -> str | None:
        return request["store_id"] or by_name.get((request["location"] or "").strip().lower())

    return of


def _open(stage: str | None) -> bool:
    return stage is not None and stage != "delivered"


def departments(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    project = _project(db, actor, project_id)
    pid = str(project_id)
    desk = _desk(db, actor, project, for_store=False)
    only = own_departments(db, actor, [pid])
    everyone = list(service._call("departments", db, project_id) or ())
    shown = [d for d in everyone if only is None or str(d.id) in only]
    plans = {str(p["project_id"]): p for p in service._call("capex_plans", db) or ()}
    capex = int(plans[pid]["capex_budget_paise"]) if pid in plans else None
    # A head knows their own department's budget, as its table on this screen always said.
    budget_seen = only is not None or actor.permissions & {"capex.view", "analytics.dashboard.view"}
    given: dict[str, int] = {}
    if capex is not None and budget_seen and everyone:
        ordered = sorted(everyone, key=lambda d: (-d.capex_share_bp, d.name))
        if sum(d.capex_share_bp for d in ordered) == service.FULL_SHARE_BP:
            amounts = split(capex, [d.capex_share_bp for d in ordered])
            given = {str(d.id): a for d, a in zip(ordered, amounts, strict=True)}
    names, committed = _names(db), desk.committed_by_department()
    stores = _stores(db, actor, project_id)
    of_store = _store_of(stores or [])
    stock = service._call("stock_lines", db, actor, project_id=project_id)
    requests, stages = desk.requisitions, desk.stages

    def one(dept_id: str | None) -> dict[str, Any]:
        mine = [r for r in requests or () if r["department_id"] == dept_id]

        def counted(rows: Rows) -> dict[str, Any]:
            before = [r for r in rows if (s := stages.get(r["id"])) and s not in BOUGHT]
            return {"count": len(rows), "open": len(before)}

        return {
            "raised": len(mine),
            "open": sum(1 for r in mine if _open(stages.get(r["id"]))),
            "awaiting_approval": sum(1 for r in mine if stages.get(r["id"]) in IN_APPROVAL),
            "committed_paise": None if committed is None else committed.get(dept_id or "", 0),
            "requisitions": [
                {**desk._requisition(r), "value_paise": r["estimated_value_paise"]}
                | {"status": r["status"]}
                for r in mine
            ],
            "deliveries": desk.coming(lambda r: r["department_id"] == dept_id),
            "kinds": [
                {
                    "kind": kind,
                    **counted(rows := [r for r in mine if r["kind"] == kind]),
                    "value_paise": sum(r["estimated_value_paise"] for r in rows),
                }
                for kind in KINDS
            ],
            "stores": {
                str(s["id"]): counted([r for r in mine if of_store(r) == str(s["id"])])
                for s in stores or ()
            },
        }

    rows = [
        {
            "id": str(d.id),
            "name": d.name,
            "head_user_id": str(d.head_user_id) if d.head_user_id else None,
            "head": names.get(str(d.head_user_id)),
            "capex_share_bp": d.capex_share_bp,
            "allocation_paise": given.get(str(d.id)),
            **(one(str(d.id)) if requests is not None else {}),
        }
        for d in shown
    ]
    if only is None and any(r["department_id"] is None for r in requests or ()):
        rows.append({"id": None, "name": None, "capex_share_bp": None, **one(None)})
    return {
        "project": {
            "id": pid,
            "code": project["code"],
            "business_model": project["business_model"],
            "duration_months": project["duration_months"],
            "capex_paise": capex if budget_seen and only is None else None,
        },
        "share_total_bp": sum(d.capex_share_bp for d in everyone),
        "departments": rows,
        "stores": None
        if stores is None
        else [
            {
                **_store(s, names),
                "stock_value_paise": None
                if stock is None
                else sum(x["value_paise"] for x in stock if x["store_id"] == s["id"]),
            }
            for s in stores
        ],
    }


def store(db: Session, actor: Principal, project_id: uuid.UUID, store_id: uuid.UUID) -> Any:
    """One store: who runs it, what it holds, what is on its way and what has come."""
    project = _project(db, actor, project_id)
    stores = _stores(db, actor, project_id) or []
    row = next((s for s in stores if s["id"] == store_id), None)
    if row is None or "inventory.view" not in actor.permissions:
        raise NotAvailable()
    names, sid = _names(db), str(store_id)
    desk = _desk(db, actor, project, for_store=True)
    of_store = _store_of(stores)
    held = service._call("stock_lines", db, actor, project_id=project_id, store_id=store_id)
    got = service._call("store_receipts", db, actor, store_id)
    asked = [r for r in desk.requisitions or () if of_store(r) == sid]
    return {
        "store": _store(row, names),
        "stock": None
        if held is None
        else {
            "lines": len(held),
            "value_paise": sum(x["value_paise"] for x in held),
            "low": sum(1 for x in held if x["status"] in ("low", "out_of_stock")),
            "rows": [
                {
                    "id": str(x["id"]),
                    **{k: x[k] for k in ("item_code", "description", "uom", "qty", "min_qty")},
                    **{k: x[k] for k in ("value_paise", "status")},
                }
                for x in held[:STOCK_ROWS]
            ],
        },
        "deliveries": desk.coming(lambda r: of_store(r) == sid),
        "receipts": None
        if got is None
        else {
            **got,
            "rows": [
                {k: g[k] for k in ("id", "number", "po_id", "po_number", "received_on")}
                | {k: g[k] for k in ("challan_no", "challan_file", "qty_accepted")}
                | {"by": names.get(g["recorded_by"])}
                for g in got["rows"]
            ],
        },
        "requisitions": None
        if desk.requisitions is None
        else {
            "count": len(asked),
            "rows": [
                {
                    **{k: r[k] for k in ("id", "number", "kind", "description", "status")},
                    "stage": desk.stages.get(r["id"]),
                }
                for r in asked[:REQUEST_ROWS]
            ],
        },
    }
