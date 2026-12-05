"""Inventory & Assets (prototype "Inventory & Assets", "Department Views - Stores")."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.inventory import assets, reusable, stock, stores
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


# -- assets ---------------------------------------------------------------------------------

ManageAssets = Annotated[RequestContext, Depends(requires(CAPABILITY, "inventory.assets.manage"))]
Paise = Annotated[int, Field(gt=0, le=10**15)]


class AssetIn(BaseModel):
    model_config = {"extra": "forbid"}
    name: Annotated[str, Field(min_length=1, max_length=200)]
    asset_class: Annotated[str, Field(max_length=40)]
    project_id: uuid.UUID
    store_id: uuid.UUID | None = None
    purchase_date: date
    cost_paise: Paise
    custodian: Annotated[str, Field(max_length=120)] | None = None
    vendor_name: Annotated[str, Field(max_length=200)] | None = None
    serial_no: Annotated[str, Field(max_length=80)] | None = None
    hsn_code: Annotated[str, Field(max_length=12)] | None = None
    warranty_till: date | None = None
    method: Literal["SLM", "WDV"] | None = None
    life_years: Annotated[int, Field(ge=1, le=60)] | None = None


class AssetStatusIn(BaseModel):
    model_config = {"extra": "forbid"}
    status: Literal["in_use", "idle", "under_repair"]


class AssetTransferIn(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: uuid.UUID
    store_id: uuid.UUID | None = None
    custodian: Annotated[str, Field(max_length=120)] | None = None


class DisposeIn(BaseModel):
    model_config = {"extra": "forbid"}
    disposed_on: date
    sale_value_paise: Annotated[int, Field(ge=0, le=10**15)]


@router.get("/asset-policies")
def asset_policies(ctx: View) -> dict[str, Any]:
    return assets.policies()


@router.get("/assets")
def list_assets(
    ctx: View,
    project_id: uuid.UUID | None = None,
    status: Annotated[
        str | None, Query(pattern="^(in_service|in_use|idle|under_repair|disposed)$")
    ] = None,
) -> list[dict[str, Any]]:
    return assets.list_assets(ctx.db, ctx.principal, project_id=project_id, status=status)


@router.post("/assets", status_code=201)
def add_asset(body: AssetIn, ctx: ManageAssets) -> dict[str, Any]:
    return assets.add_asset(ctx.db, ctx.principal, **body.model_dump())


@router.get("/assets/{asset_id}")
def get_asset(asset_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    return assets.get_asset(ctx.db, ctx.principal, asset_id)


@router.post("/assets/{asset_id}/status")
def asset_status(asset_id: uuid.UUID, body: AssetStatusIn, ctx: ManageAssets) -> dict[str, Any]:
    return assets.set_status(ctx.db, ctx.principal, asset_id, body.status)


@router.post("/assets/{asset_id}/transfer")
def transfer_asset(asset_id: uuid.UUID, body: AssetTransferIn, ctx: ManageAssets) -> dict[str, Any]:
    return assets.transfer(ctx.db, ctx.principal, asset_id, **body.model_dump())


@router.post("/assets/{asset_id}/dispose")
def dispose_asset(asset_id: uuid.UUID, body: DisposeIn, ctx: ManageAssets) -> dict[str, Any]:
    return assets.dispose(ctx.db, ctx.principal, asset_id, **body.model_dump())


# -- reusable material ----------------------------------------------------------------------


class LotIn(BaseModel):
    model_config = {"extra": "forbid"}
    name: Annotated[str, Field(min_length=1, max_length=200)]
    project_id: uuid.UUID
    store_id: uuid.UUID | None = None
    qty: Qty
    uom: Annotated[str, Field(min_length=1, max_length=16)]
    unit_cost_paise: Paise
    max_uses: Annotated[int, Field(gt=0, le=10_000)]
    hsn_code: Annotated[str, Field(max_length=12)] | None = None
    vendor_name: Annotated[str, Field(max_length=200)] | None = None


class CycleIn(BaseModel):
    model_config = {"extra": "forbid"}
    cycles: Annotated[int, Field(ge=1, le=1000)] = 1
    damaged_qty: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=3)] = Decimal(0)


class LotTransferIn(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: uuid.UUID
    store_id: uuid.UUID | None = None
    qty: Qty


@router.get("/reusable")
def list_lots(ctx: View, project_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    return reusable.list_lots(ctx.db, ctx.principal, project_id=project_id)


@router.post("/reusable", status_code=201)
def add_lot(body: LotIn, ctx: ManageAssets) -> dict[str, Any]:
    return reusable.add_lot(ctx.db, ctx.principal, **body.model_dump())


@router.get("/reusable/{lot_id}")
def get_lot(lot_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    return reusable.get_lot(ctx.db, ctx.principal, lot_id)


@router.post("/reusable/{lot_id}/cycle")
def record_cycle(lot_id: uuid.UUID, body: CycleIn, ctx: ManageAssets) -> dict[str, Any]:
    return reusable.record_cycle(ctx.db, ctx.principal, lot_id, **body.model_dump())


@router.post("/reusable/{lot_id}/transfer")
def transfer_lot(lot_id: uuid.UUID, body: LotTransferIn, ctx: ManageAssets) -> dict[str, Any]:
    return reusable.transfer(ctx.db, ctx.principal, lot_id, **body.model_dump())
