"""Access Control endpoints for a buyer organisation's administrators."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.platform.access import service
from app.platform.identity.public import user_status

router = APIRouter(prefix="/access", tags=["access"])


def manage(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind.value != "buyer":
        raise NotAvailable()  # vendors and the platform have no buyer administration
    if "access.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ManageCtx = Annotated[RequestContext, Depends(manage)]


class Roles(BaseModel):
    roles: list[str] = Field(max_length=20)


class Overrides(BaseModel):
    grant: list[str] = Field(default_factory=list, max_length=200)
    deny: list[str] = Field(default_factory=list, max_length=200)


class RoleDefaults(BaseModel):
    grant: list[str] = Field(default_factory=list, max_length=200)
    revoke: list[str] = Field(default_factory=list, max_length=200)


class Inheritance(BaseModel):
    inherits: list[str] = Field(max_length=20)


class Scope(BaseModel):
    type: Literal["project", "department", "site", "store"]
    id: uuid.UUID | None = None  # None = all of this type


class Scopes(BaseModel):
    scopes: list[Scope] = Field(max_length=500)


@router.get("/roles")
def roles(ctx: ManageCtx) -> list[dict[str, Any]]:
    rows = ctx.db.execute(
        text("SELECT code, name, source FROM system_roles WHERE org_kind = 'buyer' ORDER BY name")
    ).all()
    perms = service.role_permissions(ctx.db, ctx.principal.org_id, [r.code for r in rows])
    return [
        {
            "code": r.code,
            "name": r.name,
            "source": r.source,
            "default_permissions": sorted(perms[r.code]),
        }
        for r in rows
    ]


@router.get("/users/{user_id}/permissions")
def user_permissions(user_id: uuid.UUID, ctx: ManageCtx) -> dict[str, Any]:
    if user_status(ctx.db, user_id) is None:
        raise NotAvailable()
    e = service.explain(
        ctx.db, org_id=ctx.principal.org_id, org_kind=ctx.principal.org_kind, user_id=user_id
    )
    return e.__dict__


@router.put("/users/{user_id}/roles", status_code=204)
def put_roles(user_id: uuid.UUID, body: Roles, ctx: ManageCtx) -> None:
    service.set_roles(ctx.db, ctx.principal, user_id=user_id, roles=set(body.roles))


@router.put("/users/{user_id}/overrides", status_code=204)
def put_overrides(user_id: uuid.UUID, body: Overrides, ctx: ManageCtx) -> None:
    service.set_overrides(
        ctx.db, ctx.principal, user_id=user_id, grant=set(body.grant), deny=set(body.deny)
    )


@router.put("/users/{user_id}/scopes", status_code=204)
def put_scopes(user_id: uuid.UUID, body: Scopes, ctx: ManageCtx) -> None:
    service.set_scopes(
        ctx.db, ctx.principal, user_id=user_id, scopes=[(s.type, s.id) for s in body.scopes]
    )


@router.put("/roles/{role}/permissions", status_code=204)
def put_role_defaults(role: str, body: RoleDefaults, ctx: ManageCtx) -> None:
    service.set_role_defaults(
        ctx.db, ctx.principal, role=role, grant=set(body.grant), revoke=set(body.revoke)
    )


@router.put("/roles/{role}/inherits", status_code=204)
def put_inheritance(role: str, body: Inheritance, ctx: ManageCtx) -> None:
    service.set_inheritance(ctx.db, ctx.principal, role=role, inherits=set(body.inherits))
