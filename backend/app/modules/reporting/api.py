"""Past Data & Forecast (prototype screen "history"): Analysis, AI forecast, Import data."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.core.http import RequestContext
from app.modules.reporting import analysis, forecast, history, live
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
    return forecast.forecast(live.every_line(ctx.db), category=category)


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
    ctx: ViewCtx, limit: Annotated[int, Query(ge=1, le=200)] = 15
) -> list[dict[str, Any]]:
    return history.imported_lines(ctx.db, limit=limit)


@router.get("/history/template")
def template(ctx: ViewCtx) -> Response:
    return Response(
        history.TEMPLATE,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="purchase-history-template.csv"'},
    )
