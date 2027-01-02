"""Brand & Theme endpoints.

Everybody in a buying company reads the brand, because every page is drawn in it. Only the
Super Admin changes it: the final design gives the screen to that role alone. The role is
read from the company's own role list, as on the Project Teams screen.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.access.public import SUPER_ADMIN, user_roles
from app.platform.branding import service

router = APIRouter(tags=["branding"])
COLOUR = re.compile(r"#[0-9A-F]{6}")


def _own(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise NotAvailable()
    return ctx


OwnCtx = Annotated[RequestContext, Depends(_own)]


def _super_admin(ctx: OwnCtx) -> RequestContext:
    if SUPER_ADMIN not in user_roles(ctx.db, ctx.principal.user_id):
        raise Forbidden("only a Super Admin may change the brand and theme")
    return ctx


AdminCtx = Annotated[RequestContext, Depends(_super_admin)]


class BrandIn(BaseModel):
    model_config = {"extra": "forbid"}

    display_name: str | None = Field(default=None, max_length=40)
    primary_colour: str
    accent_colour: str
    typeface: str
    logo: str | None = Field(default=None, max_length=service.MAX_LOGO_BYTES * 3 // 2)

    @field_validator("display_name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        name = " ".join((value or "").split())
        if any(unicodedata.category(c) in ("Cc", "Cf") for c in name):
            raise ValueError("use ordinary letters, digits and signs")
        return name or None

    @field_validator("primary_colour", "accent_colour")
    @classmethod
    def _colour(cls, value: str) -> str:
        if not COLOUR.fullmatch(value.upper()):
            raise ValueError("write the colour as # and six digits, like #0B2A4A")
        return value.upper()

    @field_validator("typeface")
    @classmethod
    def _typeface(cls, value: str) -> str:
        if value not in service.TYPEFACES:
            raise ValueError("choose one of the typefaces in the list")
        return value


@router.get("/branding")
def read_brand(ctx: OwnCtx) -> dict[str, Any]:
    """`{"brand": null}` while the company uses the original look."""
    return {"brand": service.read(ctx.db)}


@router.put("/branding")
def save_brand(body: BrandIn, ctx: AdminCtx) -> dict[str, Any]:
    try:
        logo = service.png_of(body.logo) if body.logo else None
    except service.InvalidLogo as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    service.save(
        ctx.db,
        org_id=ctx.principal.org_id,
        actor=ctx.principal.user_id,
        **body.model_dump(exclude={"logo"}),
        logo=logo,
    )
    return {"brand": service.read(ctx.db)}


@router.delete("/branding")
def restore_brand(ctx: AdminCtx) -> dict[str, Any]:
    service.restore(ctx.db, org_id=ctx.principal.org_id, actor=ctx.principal.user_id)
    return {"brand": None}
