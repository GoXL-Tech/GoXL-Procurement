"""Inventory & Assets (prototype "Inventory & Assets", "Department Views - Stores")."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.inventory import stock, stores
from app.platform.entitlements.public import requires
from app.platform.projects.public import get as get_project

CAPABILITY = "inventory.core"
router = APIRouter(prefix="/inventory", tags=["inventory"])

View = Annotated[RequestContext, Depends(requires(CAPABILITY, "inventory.view"))]
ManageStores = Annotated[RequestContext, Depends(requires(CAPABILITY, "inventory.stores.manage"))]

Name = Annotated[str, Field(min_length=1, max_length=120)]
Kind = Annotated[str, Field(min_length=1, max_length=40)]


class StoreIn(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: uuid.UUID
    name: Name
    kind: Kind
    manager_user_id: uuid.UUID | None = None
    in_charge_user_id: uuid.UUID | None = None


class StorePatch(BaseModel):
    model_config = {"extra": "forbid"}
    name: Name | None = None
    kind: Kind | None = None
    manager_user_id: uuid.UUID | None = None
    in_charge_user_id: uuid.UUID | None = None
    active: bool | None = None


# -- stores and sites ---------------------------------------------------------------------


@router.get("/store-kinds")
def store_kinds(ctx: View, project_id: uuid.UUID) -> dict[str, Any]:
    project = get_project(ctx.db, project_id)
    model = project.business_model if project else "other"
    return {"suggested": stores.kinds_for(model), "all": list(stores.ALL_KINDS)}


@router.get("/stores")
def list_stores(
    ctx: View, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> list[dict[str, Any]]:
    return stores.list_stores(ctx.db, ctx.principal, project_id=project_id)


@router.get("/stores/{store_id}")
def get_store(store_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    return stores.get_store(ctx.db, ctx.principal, store_id)


@router.post("/stores", status_code=201)
def create_store(body: StoreIn, ctx: ManageStores) -> dict[str, Any]:
    return stores.create_store(ctx.db, ctx.principal, **body.model_dump())


@router.patch("/stores/{store_id}")
def update_store(store_id: uuid.UUID, body: StorePatch, ctx: ManageStores) -> dict[str, Any]:
    return stores.update_store(ctx.db, ctx.principal, store_id, body.model_dump(exclude_unset=True))


# -- stock ----------------------------------------------------------------------------------

Move = Annotated[RequestContext, Depends(requires(CAPABILITY, "inventory.stock.move"))]
Qty = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=3)]
Text160 = Annotated[str, Field(max_length=160)]


class StockItemIn(BaseModel):
    model_config = {"extra": "forbid"}
    store_id: uuid.UUID
    material_item_id: uuid.UUID | None = None
    item_code: Annotated[str, Field(max_length=40)] | None = None
    description: Annotated[str, Field(max_length=300)] | None = None
    uom: Annotated[str, Field(max_length=16)] | None = None
    hsn_code: Annotated[str, Field(max_length=12)] | None = None
    rate_paise: Annotated[int, Field(gt=0)]
    min_qty: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=3)] = Decimal(0)
    opening_qty: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=3)] = Decimal(0)


class IssueIn(BaseModel):
    model_config = {"extra": "forbid"}
    qty: Qty
    party: Annotated[str, Field(min_length=1, max_length=160)]
    reference: Text160 | None = None


class TransferIn(BaseModel):
    model_config = {"extra": "forbid"}
    to_store_id: uuid.UUID
    qty: Qty
    note: Annotated[str, Field(max_length=500)] | None = None


class CountIn(BaseModel):
    model_config = {"extra": "forbid"}
    counted_qty: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=3)]
    min_qty: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=3)] | None = None
    reason: Annotated[str, Field(max_length=500)] | None = None


@router.get("/stock")
def list_stock(
    ctx: View,
    store_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    status: Annotated[str | None, Query(pattern="^(ok|low|out_of_stock|excess)$")] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[dict[str, Any]]:
    return stock.list_items(
        ctx.db, ctx.principal, store_id=store_id, project_id=project_id, status=status, q=q
    )


@router.post("/stock", status_code=201)
def add_stock_item(body: StockItemIn, ctx: Move) -> dict[str, Any]:
    return stock.add_item(ctx.db, ctx.principal, **body.model_dump())


@router.get("/stock/{item_id}")
def get_stock_item(item_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    return stock.get_item(ctx.db, ctx.principal, item_id)


@router.post("/stock/{item_id}/issue")
def issue(item_id: uuid.UUID, body: IssueIn, ctx: Move) -> dict[str, Any]:
    return stock.issue_or_return(ctx.db, ctx.principal, item_id, kind="issue", **body.model_dump())


@router.post("/stock/{item_id}/return")
def take_back(item_id: uuid.UUID, body: IssueIn, ctx: Move) -> dict[str, Any]:
    return stock.issue_or_return(ctx.db, ctx.principal, item_id, kind="return", **body.model_dump())


@router.post("/stock/{item_id}/transfer")
def transfer(item_id: uuid.UUID, body: TransferIn, ctx: Move) -> dict[str, Any]:
    return stock.transfer(ctx.db, ctx.principal, item_id, **body.model_dump())


@router.post("/stock/{item_id}/count")
def count(item_id: uuid.UUID, body: CountIn, ctx: Move) -> dict[str, Any]:
    return stock.count(ctx.db, ctx.principal, item_id, **body.model_dump())


@router.get("/stock-ledger")
def stock_ledger(
    ctx: View,
    store_id: uuid.UUID | None = None,
    item_code: Annotated[str | None, Query(max_length=40)] = None,
    kind: Annotated[str | None, Query(pattern="^(" + "|".join(stock.KINDS) + ")$")] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[dict[str, Any]]:
    return stock.ledger(
        ctx.db,
        ctx.principal,
        store_id=store_id,
        item_code=item_code,
        kind=kind,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
    )
