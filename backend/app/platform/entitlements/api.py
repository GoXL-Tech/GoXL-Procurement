"""HTTP routes: platform entitlement management and the caller's own capabilities."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.platform.entitlements import service
from app.platform.entitlements.public import available_capabilities, requires_platform

router = APIRouter()
PlatformCtx = Annotated[RequestContext, Depends(requires_platform("entitlements.manage"))]


class CapabilityList(BaseModel):
    capabilities: list[str] = Field(default_factory=list)


class Change(BaseModel):
    changed: list[str]
    entitlements: list[str]


class PackageIn(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_-]{2,64}$")
    name: str = Field(min_length=1, max_length=200)
    capabilities: list[str]


class ModuleSwitch(BaseModel):
    model_config = {"extra": "forbid"}

    enabled: bool


def _configure(ctx: ContextDep) -> RequestContext:
    """The company's own setup screen: a buyer Super Admin, not the platform."""
    if ctx.principal.is_platform or ctx.principal.org_kind.value != "buyer":
        raise NotAvailable()
    if "organisations.configure" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ConfigureCtx = Annotated[RequestContext, Depends(_configure)]


@router.get("/organisation/modules")
def organisation_modules(ctx: ConfigureCtx) -> list[dict[str, object]]:
    """ "Switch optional modules on or off" (screen 3): what this company is licensed for
    and what it has turned on. Licensing is the platform's; switching is the company's."""
    return service.module_switches(ctx.db, ctx.principal.org_id)


@router.put("/organisation/modules/{capability_id}")
def switch_organisation_module(
    capability_id: str, body: ModuleSwitch, ctx: ConfigureCtx
) -> list[dict[str, object]]:
    return service.set_module_switch(
        ctx.db,
        org_id=ctx.principal.org_id,
        actor=ctx.principal.user_id,
        capability_id=capability_id,
        enabled=body.enabled,
    )


@router.get("/me/capabilities", response_model=CapabilityList)
def my_capabilities(ctx: ContextDep) -> CapabilityList:
    if ctx.principal.is_platform:
        return CapabilityList()
    caps = available_capabilities(ctx.db, ctx.principal.org_id)
    return CapabilityList(capabilities=sorted(caps))


@router.get("/platform/organisations/{org_id}/entitlements", response_model=CapabilityList)
def get_entitlements(org_id: uuid.UUID, ctx: PlatformCtx) -> CapabilityList:
    return CapabilityList(capabilities=sorted(service.current_entitlements(ctx.db, org_id)))


@router.post("/platform/organisations/{org_id}/entitlements/grant", response_model=Change)
def grant(org_id: uuid.UUID, body: CapabilityList, ctx: PlatformCtx) -> Change:
    added = service.grant(
        ctx.db,
        org_id=org_id,
        capabilities=body.capabilities,
        source="direct",
        actor_user_id=ctx.principal.user_id,
        actor_org_id=ctx.principal.org_id,
    )
    return Change(
        changed=sorted(added), entitlements=sorted(service.current_entitlements(ctx.db, org_id))
    )


@router.post("/platform/organisations/{org_id}/entitlements/revoke", response_model=Change)
def revoke(org_id: uuid.UUID, body: CapabilityList, ctx: PlatformCtx) -> Change:
    removed = service.revoke(
        ctx.db,
        org_id=org_id,
        capabilities=body.capabilities,
        actor_user_id=ctx.principal.user_id,
        actor_org_id=ctx.principal.org_id,
    )
    return Change(
        changed=sorted(removed),
        entitlements=sorted(service.current_entitlements(ctx.db, org_id)),
    )


@router.post("/platform/packages", status_code=201)
def create_package(body: PackageIn, ctx: PlatformCtx) -> dict[str, str]:
    package = service.create_package(
        ctx.db, code=body.code, name=body.name, capabilities=body.capabilities
    )
    return {"id": str(package.id), "code": package.code}


@router.post("/platform/organisations/{org_id}/packages/{code}", response_model=Change)
def assign_package(org_id: uuid.UUID, code: str, ctx: PlatformCtx) -> Change:
    added = service.assign_package(
        ctx.db,
        org_id=org_id,
        package_code=code,
        actor_user_id=ctx.principal.user_id,
        actor_org_id=ctx.principal.org_id,
    )
    return Change(
        changed=sorted(added), entitlements=sorted(service.current_entitlements(ctx.db, org_id))
    )
