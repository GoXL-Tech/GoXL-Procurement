"""Project & CAPEX Setup (screen 7): the four-step wizard and a project's plan.

Step 1 starts a draft, step 2 brings in the BOQ, step 3 is the review and the numbers,
step 4 creates the project, its departments, the plan and the allocations in one act.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Conflict, Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.capex import boq, control, opening, service, tender
from app.platform.ai_gateway.public import InvalidRequest
from app.platform.documents.public import InvalidDocument, list_for_subject, store
from app.platform.entitlements.public import requires
from app.platform.projects.public import require_visible

router = APIRouter(prefix="/capex", tags=["capex"])

BusinessModel = Literal["epc", "civil_infrastructure", "manufacturing_capex", "other"]
LineType = Literal["material", "service"]
Purpose = Literal["tender", "boq", "other"]
TenderPurpose = Literal[
    "tender", "boq", "other", "notice", "commercial", "technical", "drawings", "addendum",
    "vendor_list", "approval",
]  # fmt: skip
Risk = Literal["high", "medium", "low"]
Decision = Literal["accepted", "corrected", "rejected"]
MAX_UPLOAD = 20 * 1024 * 1024


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"capex.view", "capex.manage"} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


def _manager(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "capex.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


_WORK = ("capex.tender.contribute", "capex.tender.review")


def _tender_viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    """Screen 5 is its own screen: eight roles see it, while the setup wizard behind
    `capex.view` stays with the Super Admin (role-screen-access.md)."""
    if not {"capex.tender.view", *_WORK} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


def _tender_reviewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "capex.tender.review" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


def _tender_contributor(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    """Adds documents, marks them reviewed and writes the team's note. Deciding a condition
    is the reviewer's."""
    if not set(_WORK) & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]
ManagerCtx = Annotated[RequestContext, Depends(_manager)]
TenderViewerCtx = Annotated[RequestContext, Depends(_tender_viewer)]
TenderReviewerCtx = Annotated[RequestContext, Depends(_tender_reviewer)]
TenderContributorCtx = Annotated[RequestContext, Depends(_tender_contributor)]
Licensed = Depends(requires(service.CAPABILITY))


class DraftIn(BaseModel):
    """Step 1. Everything is optional: a draft is unfinished by definition."""

    model_config = ConfigDict(extra="forbid")

    business_model: BusinessModel | None = None
    code: str | None = Field(default=None, max_length=32)
    name: str | None = Field(default=None, max_length=200)
    client: str | None = Field(default=None, max_length=200)
    contract_value_paise: int | None = Field(default=None, ge=0)
    duration_months: int | None = Field(default=None, gt=0, le=600)
    start_date: dt.date | None = None
    state: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=255)
    target_saving_bp: int | None = Field(default=None, ge=0, le=10000)


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=300)
    uom: str = Field(min_length=1, max_length=16)
    tender_rate_paise: int = Field(ge=0)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=3)
    driver_qty: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=3)
    factor: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    waste_bp: int = Field(default=0, ge=0, le=10000)
    line_type: LineType | None = None
    category: str | None = Field(default=None, max_length=100)
    item_code: str | None = Field(default=None, max_length=40)
    department: str | None = Field(default=None, max_length=100)


class PasteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=500_000)


class DepartmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    capex_share_bp: int = Field(ge=0, le=10000)
    head_user_id: uuid.UUID | None = None


class PersonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    project_role: str = Field(min_length=1, max_length=60)


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team: list[PersonIn] = Field(default_factory=list, max_length=50)
    sites: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )


class DepartmentsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    departments: list[DepartmentIn] = Field(max_length=50)


# -- step 1 -----------------------------------------------------------------------------------


@router.get("/drafts", dependencies=[Licensed])
def list_drafts(ctx: ViewerCtx) -> list[dict[str, Any]]:
    return service.open_drafts(ctx.db)


@router.post("/drafts", status_code=201, dependencies=[Licensed])
def start_draft(body: DraftIn, ctx: ManagerCtx) -> dict[str, Any]:
    return service.start_draft(ctx.db, ctx.principal, body.model_dump(exclude_unset=True))


@router.get("/drafts/{draft_id}", dependencies=[Licensed])
def read_draft(draft_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """The draft, its BOQ and the numbers as they stand — step 3's screen."""
    return service.get_draft(ctx.db, draft_id)


@router.patch("/drafts/{draft_id}", dependencies=[Licensed])
def edit_draft(draft_id: uuid.UUID, body: DraftIn, ctx: ManagerCtx) -> dict[str, Any]:
    return service.update_draft(
        ctx.db, ctx.principal, draft_id, body.model_dump(exclude_unset=True)
    )


# -- step 2: the BOQ --------------------------------------------------------------------------


@router.get("/boq-template", dependencies=[Licensed])
def boq_template(ctx: ViewerCtx) -> dict[str, Any]:
    return boq.template()


@router.post("/drafts/{draft_id}/boq", dependencies=[Licensed])
async def import_boq(
    draft_id: uuid.UUID, ctx: ManagerCtx, file: Annotated[UploadFile, File()]
) -> list[dict[str, Any]]:
    """Replace the draft's BOQ from a CSV or .xlsx. One bad row refuses the whole import."""
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the sheet is larger than 20 MB")
    rows = boq.from_sheet(data, file.filename or "boq.csv")
    return service.replace_lines(ctx.db, ctx.principal, draft_id, rows)


@router.post("/drafts/{draft_id}/boq/paste", dependencies=[Licensed])
def paste_boq(draft_id: uuid.UUID, body: PasteIn, ctx: ManagerCtx) -> list[dict[str, Any]]:
    rows = boq.from_paste(body.text)
    return service.replace_lines(ctx.db, ctx.principal, draft_id, rows)


# -- step 3: review and the numbers -----------------------------------------------------------


@router.post("/drafts/{draft_id}/lines", status_code=201, dependencies=[Licensed])
def add_line(draft_id: uuid.UUID, body: LineIn, ctx: ManagerCtx) -> dict[str, Any]:
    """Add a line by hand, with the quantity formulator: driver quantity, factor, waste."""
    return service.add_line(ctx.db, ctx.principal, draft_id, body.model_dump())


@router.put("/drafts/{draft_id}/lines/{line_id}", dependencies=[Licensed])
def change_line(
    draft_id: uuid.UUID, line_id: uuid.UUID, body: LineIn, ctx: ManagerCtx
) -> dict[str, Any]:
    return service.change_line(ctx.db, ctx.principal, draft_id, line_id, body.model_dump())


@router.delete("/drafts/{draft_id}/lines/{line_id}", status_code=204, dependencies=[Licensed])
def remove_line(draft_id: uuid.UUID, line_id: uuid.UUID, ctx: ManagerCtx) -> None:
    service.remove_line(ctx.db, draft_id, line_id)


@router.get("/drafts/{draft_id}/totals", dependencies=[Licensed])
def draft_totals(draft_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    return service.totals(ctx.db, draft_id)


# -- step 4: departments, then create everything ----------------------------------------------


@router.put("/drafts/{draft_id}/departments", dependencies=[Licensed])
def put_departments(draft_id: uuid.UUID, body: DepartmentsIn, ctx: ManagerCtx) -> dict[str, Any]:
    return service.set_draft_departments(
        ctx.db, ctx.principal, draft_id, [d.model_dump() for d in body.departments]
    )


@router.post("/drafts/{draft_id}/create", status_code=201, dependencies=[Licensed])
def create_project_and_plan(
    draft_id: uuid.UUID, ctx: ManagerCtx, body: CreateIn | None = None
) -> dict[str, Any]:
    """The project, its departments, its CAPEX plan and every allocation, in one act; also
    its team and its stores where they are given."""
    extra = body or CreateIn()
    return service.create_everything(
        ctx.db,
        ctx.principal,
        draft_id,
        team=[person.model_dump() for person in extra.team],
        sites=extra.sites,
    )


# -- the plan afterwards ----------------------------------------------------------------------


@router.get("/plans", dependencies=[Licensed])
def list_plans(ctx: ViewerCtx) -> list[dict[str, Any]]:
    """Every project's plan, for the Projects & Budget table, with what has been
    committed against each (Purchase Orders), or null figures where nobody records it."""
    return service.plans(ctx.db, ctx.principal)


@router.get("/control", dependencies=[Licensed])
def budget_control(ctx: ViewerCtx) -> list[dict[str, Any]]:
    """Every project from tender to what is left, one row each."""
    return control.control(ctx.db, ctx.principal)


@router.get("/projects/{project_id}/control", dependencies=[Licensed])
def project_control(project_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """The same for one project, with every material of it against its budget."""
    return control.one_project(ctx.db, ctx.principal, project_id)


@router.get("/projects/{project_id}/plan", dependencies=[Licensed])
def project_plan(project_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    """What Projects & Budget and Department Views show in rupees."""
    require_visible(ctx.db, ctx.principal, project_id)
    return service.plan(ctx.db, project_id, ctx.principal)


# -- documents (tender copy, BOQ file, other) --------------------------------------------------


@router.get("/drafts/{draft_id}/documents", dependencies=[Licensed])
def list_documents(draft_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    service.get_draft(ctx.db, draft_id)
    return [
        {
            "id": str(m.id),
            "purpose": m.purpose,
            "filename": m.safe_filename,
            "size_bytes": m.size_bytes,
            "uploaded_at": m.uploaded_at.isoformat(),
        }
        for m in list_for_subject(
            ctx.db, owner_module=service.MODULE, subject=("capex_draft", str(draft_id))
        )
    ]


@router.post("/drafts/{draft_id}/documents", status_code=201, dependencies=[Licensed])
async def attach_document(
    draft_id: uuid.UUID,
    ctx: ManagerCtx,
    purpose: Annotated[Purpose, Form()],
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Keep the tender copy and the BOQ file with the draft.

    The reference also reads the tender and suggests the completion period, LD, defect
    liability and EMD. That needs `ai_gateway`, which is not built, so the file is stored
    and nothing is extracted from it.
    """
    service.get_draft(ctx.db, draft_id)
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the file is larger than 20 MB")
    try:
        meta = store(
            ctx.db,
            org_id=ctx.principal.org_id,
            owner_module=service.MODULE,
            purpose=purpose,
            filename=file.filename or "attachment",
            data=data,
            subject=("capex_draft", str(draft_id)),
            uploaded_by=ctx.principal.user_id,
        )
    except InvalidDocument as exc:
        raise Conflict(str(exc)) from exc
    return {"id": str(meta.id), "purpose": meta.purpose, "filename": meta.safe_filename}


# -- screen 5: Tender & Project Plan -----------------------------------------------------------


class ConditionIn(BaseModel):
    """A condition typed in by a person — the ordinary path while no provider is configured."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=3, max_length=40)
    quoted_text: str = Field(min_length=1, max_length=4000)
    risk: Risk | None = None
    note: str = Field(default="", max_length=2000)
    comment: str = Field(default="", max_length=2000)
    action: str = Field(default="", max_length=2000)


class DecisionIn(BaseModel):
    """What a reviewer decided. Every field is optional: rating the risk, writing a note and
    settling the clause are three separate acts a screen does one at a time."""

    model_config = ConfigDict(extra="forbid")

    risk: Risk | None = None
    note: str | None = Field(default=None, max_length=2000)
    quoted_text: str | None = Field(default=None, min_length=1, max_length=4000)
    comment: str | None = Field(default=None, max_length=2000)
    action: str | None = Field(default=None, max_length=2000)
    decision: Decision | None = None


class KindOfDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: TenderPurpose


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(max_length=2000)


@router.get("/projects/{project_id}/tender", dependencies=[Licensed])
def tender_overview(project_id: uuid.UUID, ctx: TenderViewerCtx) -> dict[str, Any]:
    """The counts, the labels the AI tab must carry, and what this screen cannot show."""
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.overview(ctx.db, project_id)


@router.get("/projects/{project_id}/tender/documents", dependencies=[Licensed])
def tender_documents(project_id: uuid.UUID, ctx: TenderViewerCtx) -> list[dict[str, Any]]:
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.documents(ctx.db, project_id)


@router.post("/projects/{project_id}/tender/documents", status_code=201, dependencies=[Licensed])
async def add_tender_document(
    project_id: uuid.UUID,
    ctx: TenderContributorCtx,
    file: Annotated[UploadFile, File()],
    purpose: Annotated[TenderPurpose | None, Form()] = None,
) -> dict[str, Any]:
    """Store a file against the project and put it in the tender pack. What kind of document
    it is, when nobody says, is read from its name and can be changed."""
    kind = purpose or tender.purpose_of(file.filename or "")
    require_visible(ctx.db, ctx.principal, project_id)
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the file is larger than 20 MB")
    try:
        meta = store(
            ctx.db,
            org_id=ctx.principal.org_id,
            owner_module=service.MODULE,
            purpose=kind,
            filename=file.filename or "attachment",
            data=data,
            subject=("capex_project", str(project_id)),
            uploaded_by=ctx.principal.user_id,
        )
    except InvalidDocument as exc:
        raise Conflict(str(exc)) from exc
    return tender.register(ctx.db, ctx.principal, project_id, meta.id, kind)


@router.get("/projects/{project_id}/tender/documents/{document_id}/link", dependencies=[Licensed])
def open_tender_document(
    project_id: uuid.UUID, document_id: uuid.UUID, ctx: TenderViewerCtx
) -> dict[str, Any]:
    require_visible(ctx.db, ctx.principal, project_id)
    return {"url": tender.link(ctx.db, ctx.principal, project_id, document_id)}


@router.post(
    "/projects/{project_id}/tender/documents/{document_id}/reviewed", dependencies=[Licensed]
)
def mark_tender_document_read(
    project_id: uuid.UUID, document_id: uuid.UUID, ctx: TenderContributorCtx
) -> dict[str, Any]:
    """A person says they have read this file. Only a person can say that."""
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.mark_reviewed(ctx.db, ctx.principal, project_id, document_id)


@router.patch("/projects/{project_id}/tender/documents/{document_id}", dependencies=[Licensed])
def change_tender_document(
    project_id: uuid.UUID, document_id: uuid.UUID, body: KindOfDocument, ctx: TenderContributorCtx
) -> dict[str, Any]:
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.set_purpose(ctx.db, ctx.principal, project_id, document_id, body.purpose)


@router.get("/projects/{project_id}/tender/conditions", dependencies=[Licensed])
def tender_conditions(project_id: uuid.UUID, ctx: TenderViewerCtx) -> list[dict[str, Any]]:
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.conditions(ctx.db, project_id)


@router.post("/projects/{project_id}/tender/conditions", status_code=201, dependencies=[Licensed])
def add_tender_condition(
    project_id: uuid.UUID, body: ConditionIn, ctx: TenderReviewerCtx
) -> dict[str, Any]:
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.add_condition(ctx.db, ctx.principal, project_id, body.model_dump())


@router.patch("/projects/{project_id}/tender/conditions/{condition_id}", dependencies=[Licensed])
def decide_tender_condition(
    project_id: uuid.UUID, condition_id: uuid.UUID, body: DecisionIn, ctx: TenderReviewerCtx
) -> dict[str, Any]:
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.decide(
        ctx.db, ctx.principal, project_id, condition_id, body.model_dump(exclude_unset=True)
    )


@router.put("/projects/{project_id}/tender/conditions/{condition_id}/note", dependencies=[Licensed])
def note_on_tender_condition(
    project_id: uuid.UUID, condition_id: uuid.UUID, body: NoteIn, ctx: TenderContributorCtx
) -> dict[str, Any]:
    """The team's own note. It decides nothing about the condition."""
    require_visible(ctx.db, ctx.principal, project_id)
    return tender.decide(
        ctx.db, ctx.principal, project_id, condition_id, {"note": body.note.strip()}
    )


@router.delete(
    "/projects/{project_id}/tender/conditions/{condition_id}",
    status_code=204,
    dependencies=[Licensed],
)
def remove_tender_condition(
    project_id: uuid.UUID, condition_id: uuid.UUID, ctx: TenderReviewerCtx
) -> None:
    require_visible(ctx.db, ctx.principal, project_id)
    tender.remove_condition(ctx.db, ctx.principal, project_id, condition_id)


@router.post("/projects/{project_id}/tender/extract", dependencies=[Licensed])
def extract_tender_conditions(project_id: uuid.UUID, ctx: TenderReviewerCtx) -> dict[str, Any]:
    """Ask the AI gateway to read the tender files. Whatever comes back is a **pending**
    suggestion for a person to decide; with no provider configured nothing comes back and
    the answer says to enter the conditions by hand."""
    require_visible(ctx.db, ctx.principal, project_id)
    try:
        return tender.extract(ctx.db, ctx.principal, project_id)
    except InvalidRequest as exc:
        raise Conflict(str(exc)) from exc


# -- before this system ------------------------------------------------------------------


class OpeningMonth(BaseModel):
    model_config = ConfigDict(extra="forbid")
    month: Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
    committed_paise: Annotated[int, Field(ge=0, le=10**15)]


class OpeningIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orders: Annotated[int, Field(ge=0, le=10**6)]
    committed_paise: Annotated[int, Field(ge=0, le=10**15)]
    received_paise: Annotated[int, Field(ge=0, le=10**15)]
    saving_paise: Annotated[int, Field(ge=-(10**15), le=10**15)]
    by_month: Annotated[list[OpeningMonth], Field(max_length=120)]


@router.put("/projects/{project_id}/opening", dependencies=[Licensed])
def set_opening(project_id: uuid.UUID, body: OpeningIn, ctx: ManagerCtx) -> dict[str, Any]:
    """The project's totals from before this system was used, ex-GST."""
    require_visible(ctx.db, ctx.principal, project_id)
    return opening.set_opening(ctx.db, ctx.principal, project_id, body.model_dump())
