"""History log endpoints (Analytics & Reports): list with filters, filter choices, CSV."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.history import service

router = APIRouter(tags=["history"])


def _viewer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    if "history.view" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]
Text = Annotated[str | None, Query(max_length=128)]


def _dates(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "the start date is after the end date")


@router.get("/history/events")
def list_events(
    ctx: ViewerCtx,
    user_id: uuid.UUID | None = None,
    role: Text = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    area: Text = None,
    action: Text = None,
    subject_type: Annotated[str | None, Query(max_length=64)] = None,
    subject_id: Annotated[str | None, Query(max_length=64)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE)] = service.PAGE,
) -> dict[str, Any]:
    """Who did what and when, newest first. Use `next_before_id` for the next page."""
    _dates(date_from, date_to)
    return service.events(
        ctx.db,
        user_id=user_id,
        role=role,
        q=q,
        area=area,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        date_from=date_from,
        date_to=date_to,
        before_id=before_id,
        limit=limit,
    )


@router.get("/history/filters")
def filter_choices(ctx: ViewerCtx) -> dict[str, Any]:
    return service.filters(ctx.db)


@router.get("/history/export.csv")
def export(
    ctx: ViewerCtx,
    user_id: uuid.UUID | None = None,
    role: Text = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    area: Text = None,
    action: Text = None,
    subject_type: Annotated[str | None, Query(max_length=64)] = None,
    subject_id: Annotated[str | None, Query(max_length=64)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Response:
    """Up to 10,000 rows as a spreadsheet file. Every export is itself recorded."""
    _dates(date_from, date_to)
    body = service.export_csv(
        ctx.db,
        ctx.principal,
        user_id=user_id,
        role=role,
        q=q,
        area=area,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        date_from=date_from,
        date_to=date_to,
    )
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="history-log.csv"',
            "Cache-Control": "no-store",
        },
    )
