from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.http import RequestContext
from app.platform.entitlements.public import requires
from tests.fixtures.refmod.public import count_items

router = APIRouter(prefix="/refdep")
Ctx = Annotated[RequestContext, Depends(requires("refdep.basic"))]


@router.get("/summary")
def summary(ctx: Ctx) -> dict[str, int]:
    return {"items": count_items(ctx.db, ctx.principal.org_id)}
