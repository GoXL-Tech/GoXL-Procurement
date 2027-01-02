"""Material Reconciliation: see each material's figures, and enter progress and use."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.reconciliation import service
from app.platform.entitlements.public import requires

router = APIRouter(
    prefix="/reconciliation",
    tags=["reconciliation"],
    dependencies=[Depends(requires(service.CAPABILITY))],
)
Quantity = Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=3)]
Percent = Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]


def _needs(permission: str) -> Any:
    def dependency(ctx: ContextDep) -> RequestContext:
        if ctx.principal.org_kind is not OrgKind.BUYER:
            raise Forbidden()
        if permission not in ctx.principal.permissions:
            raise Forbidden()
        return ctx

    return dependency


ViewCtx = Annotated[RequestContext, Depends(_needs("reconciliation.view"))]
RecordCtx = Annotated[RequestContext, Depends(_needs("reconciliation.record"))]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Entry(Body):
    """A figure left out stays as it is. Empty is not a figure: send 0."""

    key: str = Field(min_length=1, max_length=300)
    done_percent: Percent = Decimal(0)
    used: Quantity = Decimal(0)
    received: Quantity = Decimal(0)


class EntriesIn(Body):
    materials: list[Entry] = Field(min_length=1, max_length=5000)


@router.get("/projects")
def projects(ctx: ViewCtx) -> list[dict[str, Any]]:
    return service.projects(ctx.db, ctx.principal)


@router.get("/projects/{project_id}")
def overview(project_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.overview(ctx.db, ctx.principal, project_id)


@router.put("/projects/{project_id}")
def enter(project_id: uuid.UUID, body: EntriesIn, ctx: RecordCtx) -> dict[str, Any]:
    rows = [entry.model_dump(exclude_unset=True) for entry in body.materials]
    return service.enter(ctx.db, ctx.principal, project_id, rows)
