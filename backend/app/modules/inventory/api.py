"""Inventory & Assets (prototype "Inventory & Assets", "Department Views - Stores")."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.inventory import stores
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
