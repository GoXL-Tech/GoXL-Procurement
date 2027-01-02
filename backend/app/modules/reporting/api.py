"""Past Data & Forecast (prototype screen "history"): Analysis, AI forecast, Import data."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.reporting import analysis, history, insights, live, reports
from app.platform.ai_gateway import public as ai
from app.platform.audit.public import record
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/reporting", tags=["reporting"])

ViewCtx = Annotated[RequestContext, Depends(requires(history.CAPABILITY, "reporting.view"))]
ImportCtx = Annotated[RequestContext, Depends(requires(history.CAPABILITY, "reporting.import"))]
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_PASTED_CHARS = 400_000


class Removal(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=500)]


@router.get("/history/analysis")
def history_analysis(
    ctx: ViewCtx,
    year: Annotated[int | None, Query(ge=1990, le=2100)] = None,
    category: Annotated[str | None, Query(max_length=100)] = None,
    project: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    lines = live.every_line(ctx.db)
    return analysis.analysis(lines, year=year, category=category, project=project)


@router.get("/forecast")
def purchase_forecast(
    ctx: ViewCtx, category: Annotated[str | None, Query(max_length=100)] = None
) -> dict[str, Any]:
    return insights.purchase_forecast(ctx.db, ctx.principal, category)


@router.post("/forecast/explain")
def explain_forecast(
    ctx: ViewCtx, category: Annotated[str | None, Query(max_length=100)] = None
) -> dict[str, Any]:
    """The same forecast put into words by AI. The formula's figures stay as they are."""
    return ai.explain(
        ctx.db,
        capability="purchase.explain_forecast.v1",
        org_id=ctx.principal.org_id,
        user_id=ctx.principal.user_id,
        data=insights.purchase_forecast(ctx.db, ctx.principal, category),
    )


@router.post("/history/import")
async def import_history(
    ctx: ImportCtx,
    file: Annotated[UploadFile | None, File()] = None,
    pasted: Annotated[str | None, Form(max_length=MAX_PASTED_CHARS)] = None,
    confirm: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    """Preview first (confirm=false); confirm=true imports the valid lines."""
    data = await file.read(MAX_FILE_BYTES + 1) if file is not None else None
    if data is not None and len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "the file is larger than 5 MB")
    try:
        return history.import_history(
            ctx.db,
            ctx.principal,
            filename=file.filename if file is not None else None,
            data=data,
            pasted=pasted,
            confirm=confirm,
        )
    except history.InvalidImport as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/history/imports")
def list_imports(ctx: ViewCtx) -> list[dict[str, Any]]:
    return history.imports(ctx.db)


@router.post("/history/imports/{batch_id}/remove", status_code=204)
def remove_import(batch_id: uuid.UUID, body: Removal, ctx: ImportCtx) -> None:
    try:
        history.remove_import(ctx.db, ctx.principal, batch_id, body.reason)
    except history.InvalidImport as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/history/lines")
def imported_lines(
    ctx: ViewCtx,
    limit: Annotated[int, Query(ge=1, le=200)] = 15,
    project: Annotated[str | None, Query(max_length=60)] = None,
) -> list[dict[str, Any]]:
    return history.imported_lines(ctx.db, limit=limit, project=project)


@router.get("/history/template")
def template(ctx: ViewCtx) -> Response:
    return Response(
        history.TEMPLATE,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="purchase-history-template.csv"'},
    )


# -- Analytics & Reports (prototype screen "reports") ------------------------------------

ReportsCtx = Annotated[
    RequestContext, Depends(requires(history.CAPABILITY, "reporting.reports.view"))
]
ReportKey = Literal[
    "project_wise",
    "vendor_comparison",
    "l1_l2_l3",
    "po_register",
    "material_consumption",
    "budget_variance",
    "savings",
    "vendor_performance",
    "pending_procurement",
    "bulk_utilisation",
    "delivery_delay",
]


@router.get("/analytics")
def management_analytics(ctx: ReportsCtx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The Management analytics tab: headline figures and the four charts."""
    return reports.analytics(ctx.db, ctx.principal, project_id)


@router.get("/analytics/more")
def more_charts(ctx: ReportsCtx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """This system's own charts, which the screen shows below those of the final design."""
    return insights.more_charts(ctx.db, ctx.principal, project_id)


@router.get("/reports")
def report_catalogue(ctx: ReportsCtx) -> list[dict[str, Any]]:
    """The Reports tab: each report, and whether it can be produced."""
    return reports.catalogue()


@router.get("/reports/{key}")
def report_preview(
    key: ReportKey, ctx: ReportsCtx, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    return reports.report(ctx.db, ctx.principal, key, project_id)


@router.get("/reports/{key}/export.csv")
def report_export(key: ReportKey, ctx: ReportsCtx, project_id: uuid.UUID | None = None) -> Response:
    data = reports.report(ctx.db, ctx.principal, key, project_id)
    if not data["available"]:
        raise HTTPException(409, data["reason"])
    record(
        ctx.db,
        org_id=ctx.principal.org_id,
        actor_user_id=ctx.principal.user_id,
        action="reporting.report_exported",
        subject_type="report",
        subject_id=key,
        data={"project_id": str(project_id) if project_id else None, "rows": len(data["rows"])},
    )
    return Response(
        content=reports.to_csv(data),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{key}.csv"'},
    )
