"""Market Rate Intelligence (prototype screen "market"): price movement of construction
materials from free official sources, and its forecast.

Companies read (`market_rates.view`); the Platform Administrator loads the official files
everybody reads (`market_rates.publish`, provider level: companies get 404).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.market_rates import benchmarks, links, service
from app.modules.market_rates import jobs as _jobs  # noqa: F401 - schedules the download
from app.modules.market_rates.basket import GROUPS
from app.platform.ai_gateway import public as ai
from app.platform.entitlements.public import requires, requires_platform

router = APIRouter(tags=["market_rates"])

ViewCtx = Annotated[RequestContext, Depends(requires(service.CAPABILITY, "market_rates.view"))]
ManageCtx = Annotated[RequestContext, Depends(requires(service.CAPABILITY, "market_rates.manage"))]
PublishCtx = Annotated[RequestContext, Depends(requires_platform("market_rates.publish"))]
MAX_FILE_BYTES = 10 * 1024 * 1024


class Removal(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=500)]


@router.get("/market-rates")
def overview(
    ctx: ViewCtx, group: Annotated[str | None, Query(max_length=60)] = None
) -> dict[str, Any]:
    """One card per material: latest index, change on the month and over 12 months."""
    if group is not None and group not in GROUPS:
        raise HTTPException(422, "unknown group")
    return service.overview(ctx.db, group=group)


@router.get("/market-rates/materials/{code}")
def material(
    code: str,
    ctx: ViewCtx,
    year: Annotated[int | None, Query(ge=2012, le=2100)] = None,
) -> dict[str, Any]:
    """One material's twelve months (the last twelve, or January-December of `year`) and
    the next twelve months' forecast."""
    return service.material(ctx.db, code, year=year)


@router.get("/market-rates/materials/{code}/forecast")
def material_forecast(
    code: str,
    ctx: ViewCtx,
    by: Literal["month", "year"] = "month",
    months: Annotated[int, Query(ge=1, le=12)] = 12,
    history: Annotated[int, Query(ge=1, le=60)] = 12,
    rate_paise: Annotated[int | None, Query(gt=0, le=10**13)] = None,
) -> dict[str, Any]:
    """Expected prices. `by=month`: the next `months` months, after the last `history` ones.
    `by=year`: the last five years compared, and the next year they lead to. `rate_paise`
    is today's price of one unit, to see the same figures in rupees."""
    return service.material_forecast(
        ctx.db, code, by=by, months=months, history=history, rate_paise=rate_paise
    )


@router.post("/market-rates/materials/{code}/forecast/explain")
def explain_forecast(
    code: str, ctx: ViewCtx, by: Literal["month", "year"] = "month"
) -> dict[str, Any]:
    """The same forecast put into words by AI. The formula's figures stay as they are."""
    return ai.explain(
        ctx.db,
        capability="market.explain_forecast.v1",
        org_id=ctx.principal.org_id,
        user_id=ctx.principal.user_id,
        data=service.material_forecast(ctx.db, code, by=by),
    )


@router.get("/market-rates/benchmarks")
def vendor_quotes(ctx: ViewCtx) -> dict[str, Any]:
    """ "Vendor quotes vs market benchmark": per material line, the benchmark typed into
    Material Master, the last purchase and the best open quote, and how far it is above."""
    return benchmarks.vendor_quotes(ctx.db, ctx.principal)


@router.get("/market-rates/benchmarks/{project_line_id}")
def source_comparison(project_line_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    """ "Source comparison": one material line's rates side by side."""
    return benchmarks.source_comparison(ctx.db, ctx.principal, project_line_id)


@router.post("/platform/market-rates/wpi/import")
async def import_wpi(
    ctx: PublishCtx,
    file: Annotated[UploadFile, File()],
    confirm: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    """The Office of the Economic Adviser's monthly index file. Preview first
    (confirm=false); confirm=true makes it what every company reads. The old 2011-12 file is
    taken too: it only adds the years before April 2023."""
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "the file is larger than 10 MB")
    try:
        return service.import_wpi(
            ctx.db, ctx.principal, data=data, filename=file.filename or "wpi.xlsx", confirm=confirm
        )
    except service.InvalidFile as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/platform/market-rates/imports")
def list_imports(ctx: PublishCtx) -> list[dict[str, Any]]:
    return service.imports(ctx.db)


@router.post("/platform/market-rates/imports/{import_id}/remove", status_code=204)
def remove_import(import_id: uuid.UUID, body: Removal, ctx: PublishCtx) -> None:
    service.remove_import(ctx.db, ctx.principal, import_id, body.reason)


# -- rupee market rate from the official index (founder, MR-1) -------------------------------


class LinkIn(BaseModel):
    model_config = {"extra": "forbid"}
    commodity_code: Annotated[str, Field(min_length=1, max_length=20)]
    base_month: date | None = None  # default: the index's latest month
    base_rate_paise: Annotated[int | None, Field(default=None, gt=0, le=10**13)] = None


@router.get("/market-rates/links")
def list_links(ctx: ViewCtx) -> list[dict[str, Any]]:
    """The materials this company has linked to the official index."""
    return [
        {**v, "commodity": links.NAMES.get(v["commodity_code"])}
        for v in links.links(ctx.db).values()
    ]


@router.put("/market-rates/links/{item_id}")
def set_link(item_id: uuid.UUID, body: LinkIn, ctx: ManageCtx) -> dict[str, Any]:
    try:
        return links.set_link(ctx.db, ctx.principal, item_id, **body.model_dump())
    except links.InvalidLink as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/market-rates/links/{item_id}", status_code=204)
def remove_link(item_id: uuid.UUID, ctx: ManageCtx) -> None:
    links.remove_link(ctx.db, ctx.principal, item_id)
