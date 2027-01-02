"""Project Schedule: draft, change, freeze, measure, and the documents behind it."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.errors import Conflict, Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.core.sheets import xlsx_reply
from app.modules.schedule import service
from app.platform.documents.public import download_link
from app.platform.entitlements.public import requires

router = APIRouter(
    prefix="/schedule",
    tags=["schedule"],
    dependencies=[Depends(requires(service.CAPABILITY))],
)
MAX_UPLOAD = 25 * 1024 * 1024
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Days = Annotated[int, Field(ge=1, le=5000)]
Months = Annotated[int, Field(ge=1, le=120)]
Day = Annotated[dt.date, Field(ge=dt.date(2000, 1, 1), le=dt.date(2100, 1, 1))]


def _needs(permission: str) -> Any:
    def dependency(ctx: ContextDep) -> RequestContext:
        if ctx.principal.org_kind is not OrgKind.BUYER:
            raise Forbidden()
        if permission not in ctx.principal.permissions:
            raise Forbidden()
        return ctx

    return dependency


ViewCtx = Annotated[RequestContext, Depends(_needs("schedule.view"))]
ManageCtx = Annotated[RequestContext, Depends(_needs("schedule.manage"))]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftIn(Body):
    start_date: Day
    months: Months


class TimeIn(Body):
    start_date: Day | None = None
    months: Months | None = None


class ActivityIn(Body):
    name: Name
    start: Day
    days: Days


class ActivityChange(Body):
    name: Name | None = None
    start: Day | None = None
    days: Days | None = None
    follows: uuid.UUID | None = None
    gangs: Annotated[int, Field(ge=0, le=500)] | None = None
    percent: Annotated[int, Field(ge=0, le=100)] | None = None
    started_on: Day | None = None


class KindIn(Body):
    kind: Literal[
        "boq", "tender", "contract", "drawing", "specification", "client_schedule", "other"
    ]


@router.get("/projects/{project_id}")
def see(project_id: uuid.UUID, ctx: ViewCtx, as_of: Day | None = None) -> dict[str, Any]:
    return service.view(ctx.db, ctx.principal, project_id, as_of=as_of)


@router.post("/projects/{project_id}/draft", status_code=201)
def draft(project_id: uuid.UUID, body: DraftIn, ctx: ManageCtx) -> dict[str, Any]:
    return service.draft(ctx.db, ctx.principal, project_id, **body.model_dump())


@router.patch("/projects/{project_id}")
def set_time(project_id: uuid.UUID, body: TimeIn, ctx: ManageCtx) -> dict[str, Any]:
    return service.set_time(ctx.db, ctx.principal, project_id, **body.model_dump())


@router.post("/projects/{project_id}/baseline")
def freeze(project_id: uuid.UUID, ctx: ManageCtx) -> dict[str, Any]:
    return service.freeze(ctx.db, ctx.principal, project_id)


@router.post("/projects/{project_id}/activities", status_code=201)
def add_activity(project_id: uuid.UUID, body: ActivityIn, ctx: ManageCtx) -> dict[str, Any]:
    return service.add_activity(ctx.db, ctx.principal, project_id, **body.model_dump())


@router.patch("/projects/{project_id}/activities/{activity_id}")
def change_activity(
    project_id: uuid.UUID, activity_id: uuid.UUID, body: ActivityChange, ctx: ManageCtx
) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    return service.change_activity(ctx.db, ctx.principal, project_id, activity_id, changes)


@router.delete("/projects/{project_id}/activities/{activity_id}")
def remove_activity(
    project_id: uuid.UUID, activity_id: uuid.UUID, ctx: ManageCtx
) -> dict[str, Any]:
    return service.remove_activity(ctx.db, ctx.principal, project_id, activity_id)


@router.get("/projects/{project_id}/schedule.xlsx")
def workbook(project_id: uuid.UUID, ctx: ViewCtx) -> Response:
    return xlsx_reply(*service.workbook(ctx.db, ctx.principal, project_id))


@router.post("/projects/{project_id}/documents", status_code=201)
async def add_document(
    project_id: uuid.UUID, ctx: ManageCtx, file: Annotated[UploadFile, File()]
) -> dict[str, Any]:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the file is larger than 25 MB")
    return service.add_document(
        ctx.db, ctx.principal, project_id, filename=file.filename or "file", data=data
    )


@router.patch("/documents/{document_id}")
def set_document_kind(document_id: uuid.UUID, body: KindIn, ctx: ManageCtx) -> dict[str, Any]:
    return service.set_document_kind(ctx.db, ctx.principal, document_id, body.kind)


@router.delete("/documents/{document_id}", status_code=204)
def remove_document(document_id: uuid.UUID, ctx: ManageCtx) -> None:
    service.remove_document(ctx.db, ctx.principal, document_id)


@router.post("/documents/{document_id}/limits/{at}/milestone", status_code=201)
def add_milestone(document_id: uuid.UUID, at: int, ctx: ManageCtx) -> dict[str, Any]:
    return service.add_milestone(ctx.db, ctx.principal, document_id, at)


@router.get("/documents/{document_id}/link")
def document_link(document_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return {
        "url": download_link(
            ctx.db,
            service.file_of(ctx.db, ctx.principal, document_id),
            owner_module=service.MODULE,
            principal=ctx.principal,
        )
    }
