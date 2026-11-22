from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.core.http import RequestContext
from app.platform.access.public import in_scope
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/refmod")
Read = Annotated[RequestContext, Depends(requires("refmod.basic"))]
Write = Annotated[RequestContext, Depends(requires("refmod.basic", "refmod.write"))]
Export = Annotated[RequestContext, Depends(requires("refmod.export"))]


class ItemIn(BaseModel):
    name: str


class ItemOut(BaseModel):
    id: uuid.UUID
    name: str


@router.post("/items", response_model=ItemOut, status_code=201)
def create(body: ItemIn, ctx: Write) -> ItemOut:
    item_id = uuid.uuid4()
    # org_id comes from the principal, never from the request body.
    ctx.db.execute(
        text("INSERT INTO ref_items (id, org_id, name) VALUES (:id, :org, :name)"),
        {"id": item_id, "org": ctx.principal.org_id, "name": body.name},
    )
    return ItemOut(id=item_id, name=body.name)


@router.get("/items", response_model=list[ItemOut])
def list_items(ctx: Read) -> list[ItemOut]:
    rows = ctx.db.execute(text("SELECT id, name FROM ref_items ORDER BY name")).all()
    return [ItemOut(id=r.id, name=r.name) for r in rows]


@router.get("/items/{item_id}", response_model=ItemOut)
def get_item(item_id: uuid.UUID, ctx: Read) -> ItemOut:
    row = ctx.db.execute(
        text("SELECT id, name FROM ref_items WHERE id = :id"), {"id": item_id}
    ).first()
    if row is None:
        raise HTTPException(404, "Not found")
    return ItemOut(id=row.id, name=row.name)


@router.patch("/items/{item_id}", response_model=ItemOut)
def rename(item_id: uuid.UUID, body: ItemIn, ctx: Write) -> ItemOut:
    row = ctx.db.execute(
        text("UPDATE ref_items SET name = :name WHERE id = :id RETURNING id, name"),
        {"id": item_id, "name": body.name},
    ).first()
    if row is None:
        raise HTTPException(404, "Not found")
    return ItemOut(id=row.id, name=row.name)


@router.delete("/items/{item_id}", status_code=204)
def delete(item_id: uuid.UUID, ctx: Write) -> None:
    result = ctx.db.execute(text("DELETE FROM ref_items WHERE id = :id"), {"id": item_id})
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(404, "Not found")


@router.get("/export")
def export(ctx: Export) -> dict[str, int]:
    n = ctx.db.execute(text("SELECT count(*) FROM ref_items")).scalar_one()
    return {"rows": int(n)}


@router.get("/projects/{project_id}/summary")
def project_summary(project_id: uuid.UUID, ctx: Read) -> dict[str, str]:
    """Scope-checked route used by access-control tests."""
    if not in_scope(ctx.db, ctx.principal, "project", project_id):
        raise HTTPException(404, "Not found")
    return {"project": str(project_id)}
