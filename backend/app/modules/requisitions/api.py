"""Material Requisitions (screen 12): the list, the new-requisition form, and submitting.

Approving happens on the approvals screen, which is `workflow`'s; this module only starts
the request and records what the engine decided.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.errors import Conflict, Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.requisitions import bulk, service

# Importing `events` here is what registers the relay handler: the module registry
# imports `api` at start-up, and nothing else would pull `events` in.
from app.modules.requisitions import events as _events  # noqa: F401
from app.platform.documents.public import InvalidDocument, list_for_subject, store
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/requisitions", tags=["requisitions"])

Kind = Literal["material", "service", "small_store"]
Priority = Literal["critical", "urgent", "normal"]
Status = Literal["draft", "pending_approval", "clarification", "approved", "rejected", "withdrawn"]


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"requisitions.view", "requisitions.view_all"} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


def _raiser(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "requisitions.raise" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]
RaiserCtx = Annotated[RequestContext, Depends(_raiser)]


class Asked(BaseModel):
    """One thing that is needed."""

    model_config = ConfigDict(extra="forbid")

    kind: Kind
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=3)
    item_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=300)
    uom: str | None = Field(default=None, max_length=16)
    estimated_rate_paise: int | None = Field(default=None, ge=0)
    specification: str | None = Field(default=None, max_length=4000)
    remarks: str | None = Field(default=None, max_length=4000)
    sac_code: str | None = Field(default=None, pattern=r"^[0-9]{4,8}$")
    scope: str | None = Field(default=None, max_length=4000)
    # BR-203: why the company should buy although the project already holds enough. A
    # company whose guard is set to `block` cannot raise such a requisition without one.
    stock_justification: str | None = Field(default=None, min_length=3, max_length=500)

    @model_validator(mode="after")
    def _kind_fields(self) -> Asked:
        if self.kind == "material" and self.item_id is None:
            raise ValueError("a material requisition names a material")
        if self.kind in ("service", "small_store") and not self.description:
            raise ValueError(f"a {self.kind} requisition needs a description")
        if self.kind == "service" and not self.uom:
            raise ValueError("a service requisition needs a unit of measure, e.g. 'job'")
        return self


class Common(BaseModel):
    """What is the same for everything on one form."""

    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    required_by: dt.date
    department_id: uuid.UUID | None = None
    location: str | None = Field(default=None, max_length=160)
    store_id: uuid.UUID | None = None
    priority: Priority = "normal"


class NewRequisition(Common, Asked):
    pass


class NewPackage(Common):
    lines: list[Asked] = Field(min_length=2, max_length=service.MAX_TOGETHER)


Purpose = Literal["drawing", "specification", "other"]
MAX_UPLOAD = 5 * 1024 * 1024


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


@router.get("", dependencies=[Depends(requires(service.CAPABILITY))])
def list_requisitions(
    ctx: ViewerCtx,
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    department_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[Status | None, Query()] = None,
    mine: Annotated[bool, Query()] = False,
    kind: Annotated[Kind | None, Query()] = None,
    priority: Annotated[Priority | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    urgent_first: Annotated[bool, Query()] = False,
) -> list[dict[str, Any]]:
    """`stage` is how far an approved requisition has come since: its RFQ, award or order."""
    rows = service.listing(
        ctx.db,
        ctx.principal,
        project_id=project_id,
        department_id=department_id,
        status=status,
        mine=mine,
        kind=kind,
        priority=priority,
        search=search,
        urgent_first=urgent_first,
    )
    return service.with_stage(ctx.db, ctx.principal, rows)


@router.get("/small-items", dependencies=[Depends(requires(service.CAPABILITY))])
def small_items(ctx: ViewerCtx) -> list[dict[str, Any]]:
    """Small items asked for before, to choose from."""
    return service.small_items(ctx.db, ctx.principal)


@router.get("/stores", dependencies=[Depends(requires(service.CAPABILITY))])
def stores(project_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    """The stores of a project a request may be for. Empty when nobody keeps them here."""
    return service.stores(ctx.db, ctx.principal, project_id)


@router.get("/before-asking", dependencies=[Depends(requires(service.CAPABILITY))])
def before_asking(project_id: uuid.UUID, item_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """The approved quantity left and the stock held, while a material is being asked for."""
    return service.before_asking(ctx.db, ctx.principal, project_id, item_id)


@router.get("/summary", dependencies=[Depends(requires(service.CAPABILITY))])
def requisition_summary(
    ctx: ViewerCtx, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> dict[str, Any]:
    """Counts and values per project and per department, for Department Views (screen 9)
    and Projects & Budget (screen 7). Declared before `/{requisition_id}` so the path is
    not read as an id."""
    return service.summary(ctx.db, ctx.principal, project_id=project_id)


@router.post("", status_code=201, dependencies=[Depends(requires(service.CAPABILITY))])
def raise_requisition(body: NewRequisition, ctx: RaiserCtx) -> dict[str, Any]:
    return service.create(ctx.db, ctx.principal, **body.model_dump())


@router.post("/package", status_code=201, dependencies=[Depends(requires(service.CAPABILITY))])
def raise_package(body: NewPackage, ctx: RaiserCtx) -> list[dict[str, Any]]:
    """Several items on one form: a requisition each, sent for approval as one."""
    common = body.model_dump(exclude={"lines"})
    return service.create_package(
        ctx.db, ctx.principal, [line.model_dump() for line in body.lines], **common
    )


@router.get("/template", dependencies=[Depends(requires(service.CAPABILITY))])
def upload_template(ctx: ViewerCtx) -> dict[str, Any]:
    """The columns a bulk upload sheet should have. Declared before `/{requisition_id}`."""
    return bulk.template()


@router.post("/bulk", status_code=201, dependencies=[Depends(requires(service.CAPABILITY))])
async def bulk_upload(
    ctx: RaiserCtx,
    project_id: Annotated[uuid.UUID, Form()],
    file: Annotated[UploadFile, File()],
) -> list[dict[str, Any]]:
    """Many requisitions from one CSV or .xlsx. All rows are checked first: if any row is
    wrong the whole upload is refused and nothing is created. Rows arrive as drafts."""
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the sheet is larger than 5 MB")
    return bulk.upload(
        ctx.db,
        ctx.principal,
        project_id=project_id,
        data=data,
        filename=file.filename or "upload.csv",
    )


@router.get("/{requisition_id}", dependencies=[Depends(requires(service.CAPABILITY))])
def read_requisition(requisition_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    return service.get(ctx.db, ctx.principal, requisition_id)


@router.post("/{requisition_id}/submit", dependencies=[Depends(requires(service.CAPABILITY))])
def submit_requisition(requisition_id: uuid.UUID, ctx: RaiserCtx) -> dict[str, Any]:
    return service.submit(ctx.db, ctx.principal, requisition_id)


@router.post("/{requisition_id}/withdraw", dependencies=[Depends(requires(service.CAPABILITY))])
def withdraw_requisition(requisition_id: uuid.UUID, body: Reason, ctx: RaiserCtx) -> dict[str, Any]:
    return service.withdraw_requisition(ctx.db, ctx.principal, requisition_id, reason=body.reason)


@router.get("/{requisition_id}/documents", dependencies=[Depends(requires(service.CAPABILITY))])
def list_documents(requisition_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    """Drawings and specifications attached to a requisition."""
    service.get(ctx.db, ctx.principal, requisition_id)  # 404 unless you may see it
    return [
        {
            "id": str(meta.id),
            "purpose": meta.purpose,
            "filename": meta.safe_filename,
            "content_type": meta.content_type,
            "size_bytes": meta.size_bytes,
            "uploaded_at": meta.uploaded_at.isoformat(),
        }
        for meta in list_for_subject(
            ctx.db,
            owner_module=service.MODULE,
            subject=(service.SUBJECT, str(requisition_id)),
        )
    ]


@router.post(
    "/{requisition_id}/documents",
    status_code=201,
    dependencies=[Depends(requires(service.CAPABILITY))],
)
async def attach_document(
    requisition_id: uuid.UUID,
    ctx: RaiserCtx,
    purpose: Annotated[Purpose, Form()],
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Attach a drawing or a specification. Only the raiser, and only while the request is
    theirs to change: once it is with the approvers the papers it was judged on stay put."""
    row = service.attachable(ctx.db, ctx.principal, requisition_id)
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the file is larger than 5 MB")
    try:
        meta = store(
            ctx.db,
            org_id=ctx.principal.org_id,
            owner_module=service.MODULE,
            purpose=purpose,
            filename=file.filename or "attachment",
            data=data,
            subject=(service.SUBJECT, str(row["id"])),
            uploaded_by=ctx.principal.user_id,
        )
    except InvalidDocument as exc:
        raise Conflict(str(exc)) from exc
    return {
        "id": str(meta.id),
        "purpose": meta.purpose,
        "filename": meta.safe_filename,
        "size_bytes": meta.size_bytes,
    }
