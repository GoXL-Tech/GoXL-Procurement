"""Cost & Margin Control: Add your BOQ, costs and limits, Our Rules, BOQ revisions.

The Super Admin turns a BOQ into a project, as with the setup wizard. Who sees and keeps the
costs, writes and agrees rules, and raises and approves changes follows the approved design's
own role table; see `docs/implementation/module-specifications/costing.md`.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Conflict, Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.costing import norms, revisions, rules, service
from app.platform.documents.public import download_link
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/costing", tags=["costing"])
Licensed = Depends(requires(service.CAPABILITY))
RulesLicensed = Depends(requires(rules.CAPABILITY))
RevisionsLicensed = Depends(requires(revisions.CAPABILITY))
MAX_UPLOAD = 20 * 1024 * 1024
LineType = Literal["sl", "lab", "sup", "b2b"]
Trade = Literal["Civil", "Mechanical", "Electrical", "Plumbing"]
Paise = Annotated[int, Field(ge=0, le=10**15)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
Margin = Annotated[Decimal, Field(ge=0, le=500, max_digits=5, decimal_places=2)]
Quantity = Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=3)]


def _needs(*any_of: str) -> Any:
    def dependency(ctx: ContextDep) -> RequestContext:
        if ctx.principal.org_kind is not OrgKind.BUYER:
            raise Forbidden()
        if not set(any_of) & set(ctx.principal.permissions):
            raise Forbidden()
        return ctx

    return dependency


ViewCtx = Annotated[RequestContext, Depends(_needs("costing.view"))]
ManageCtx = Annotated[RequestContext, Depends(_needs("costing.manage"))]
CreateCtx = Annotated[RequestContext, Depends(_needs("costing.create"))]
RuleCtx = Annotated[RequestContext, Depends(_needs("costing.rules.view"))]
DecideCtx = Annotated[RequestContext, Depends(_needs("costing.rules.decide"))]
RevisionCtx = Annotated[RequestContext, Depends(_needs("costing.revisions.view"))]
RaiseCtx = Annotated[RequestContext, Depends(_needs("costing.revisions.raise"))]
ApproveCtx = Annotated[RequestContext, Depends(_needs("costing.revisions.approve"))]
AnyCtx = Annotated[
    RequestContext,
    Depends(_needs("costing.view", "costing.rules.view", "costing.revisions.view")),
]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise Conflict("the file is larger than 20 MB")
    return data


# -- Add your BOQ -----------------------------------------------------------------------------


class Pasted(Body):
    text: str = Field(min_length=5, max_length=500_000)


class DraftLine(Body):
    id: str = Field(max_length=40)
    included: bool | None = None
    unit: str | None = Field(default=None, min_length=1, max_length=24)
    quantity: Quantity | None = None
    rate_paise: Paise | None = None
    line_type: LineType | None = None
    trade: Trade | None = None


class DraftLines(Body):
    lines: list[DraftLine] = Field(min_length=1, max_length=5000)


class Percents(Body):
    overhead_percent: Percent | None = None
    establishment_percent: Percent | None = None
    margin_percent: Margin | None = None


class NewProject(Body):
    code: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._/-]*$")
    name: str = Field(min_length=1, max_length=200)
    business_model: Literal["epc", "civil_infrastructure", "manufacturing_capex", "other"]
    duration_months: int = Field(ge=1, le=240)
    start_date: date
    client: str | None = Field(default=None, max_length=200)
    state: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=200)


@router.get("/drafts", dependencies=[Licensed])
def drafts(ctx: CreateCtx) -> list[dict[str, Any]]:
    return service.drafts(ctx.db)


@router.post("/drafts", status_code=201, dependencies=[Licensed])
async def upload_boq(ctx: CreateCtx, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """Read an Excel, CSV or PDF file. What was read is checked before anything is made."""
    data = await _read(file)
    return service.start(ctx.db, ctx.principal, filename=file.filename or "BOQ", data=data)


@router.post("/drafts/text", status_code=201, dependencies=[Licensed])
def paste_boq(body: Pasted, ctx: CreateCtx) -> dict[str, Any]:
    return service.start(ctx.db, ctx.principal, filename="Pasted text", pasted=body.text)


@router.get("/drafts/{draft_id}", dependencies=[Licensed])
def read_draft(draft_id: uuid.UUID, ctx: CreateCtx) -> dict[str, Any]:
    return service.draft(ctx.db, ctx.principal, draft_id)


@router.patch("/drafts/{draft_id}/lines", dependencies=[Licensed])
def change_lines(draft_id: uuid.UUID, body: DraftLines, ctx: CreateCtx) -> dict[str, Any]:
    changes = [x.model_dump() for x in body.lines]
    return service.change_draft_lines(ctx.db, ctx.principal, draft_id, changes)


@router.post("/drafts/{draft_id}/use-rate-sheet", dependencies=[Licensed])
def use_rate_sheet(draft_id: uuid.UUID, ctx: CreateCtx) -> dict[str, Any]:
    return service.use_rate_sheet(ctx.db, ctx.principal, draft_id)


@router.patch("/drafts/{draft_id}", dependencies=[Licensed])
def change_percents(draft_id: uuid.UUID, body: Percents, ctx: CreateCtx) -> dict[str, Any]:
    values = body.model_dump(exclude_none=True)
    return service.set_draft_percents(ctx.db, ctx.principal, draft_id, values)


@router.delete("/drafts/{draft_id}", status_code=204, dependencies=[Licensed])
def drop_draft(draft_id: uuid.UUID, ctx: CreateCtx) -> None:
    service.drop_draft(ctx.db, draft_id)


@router.post("/drafts/{draft_id}/project", status_code=201, dependencies=[Licensed])
def create_project(draft_id: uuid.UUID, body: NewProject, ctx: CreateCtx) -> dict[str, Any]:
    return service.create(ctx.db, ctx.principal, draft_id, **body.model_dump())


# -- costs and limits ---------------------------------------------------------------------------


class LineChange(Body):
    material_paise: Paise | None = None
    labour_paise: Paise | None = None
    # Sent as null: back to what the norms say, and back to the project's own margin.
    consumables_paise: Paise | None = None
    margin_percent: Margin | None = None
    rate_paise: Paise | None = None
    line_type: LineType | None = None


class StaffRow(Body):
    role: str = Field(min_length=1, max_length=80)
    people: int = Field(ge=0, le=10_000)
    monthly_paise: Paise


class SiteRow(Body):
    head: str = Field(min_length=1, max_length=80)
    monthly_paise: Paise


class BaseRate(Body):
    base_paise: Paise
    now_paise: Paise


class Contract(Body):
    retention_percent: Percent | None = None
    payment_days: Annotated[int, Field(ge=0, le=720)] | None = None
    vendor_credit_days: Annotated[int, Field(ge=0, le=720)] | None = None
    advance_percent: Percent | None = None
    guarantee_percent: Percent | None = None
    damages_percent_per_week: Percent | None = None
    damages_max_percent: Percent | None = None


class ProjectChange(Percents):
    staff: list[StaffRow] | None = Field(default=None, max_length=100)
    establishment: list[SiteRow] | None = Field(default=None, max_length=100)
    staff_spent_paise: Paise | None = None
    establishment_spent_paise: Paise | None = None
    months: int | None = Field(default=None, ge=1, le=240)
    base_rates: dict[Annotated[str, Field(max_length=120)], BaseRate] | None = Field(
        default=None, max_length=200
    )
    contract: Contract | None = None


@router.get("/projects", dependencies=[Licensed])
def projects(ctx: AnyCtx) -> list[dict[str, Any]]:
    return service.with_boq(ctx.db, ctx.principal)


@router.get("/projects/{project_id}", dependencies=[Licensed])
def costing(project_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.costing(ctx.db, ctx.principal, project_id)


@router.patch("/projects/{project_id}", dependencies=[Licensed])
def change_project(project_id: uuid.UUID, body: ProjectChange, ctx: ManageCtx) -> dict[str, Any]:
    values = body.model_dump(exclude_none=True)
    if "contract" in values:
        values["contract"] = {k: str(v) for k, v in values["contract"].items()}
    return service.set_project(ctx.db, ctx.principal, project_id, values)


@router.patch("/projects/{project_id}/lines/{line_id}", dependencies=[Licensed])
def change_line(
    project_id: uuid.UUID, line_id: uuid.UUID, body: LineChange, ctx: ManageCtx
) -> dict[str, Any]:
    clearable = {"consumables_paise", "margin_percent"}
    values = {
        k: v
        for k, v in body.model_dump(exclude_unset=True).items()
        if v is not None or k in clearable
    }
    if not values:
        raise Conflict("nothing to change")
    return service.set_line(ctx.db, ctx.principal, project_id, line_id, values)


# -- Our Rules ------------------------------------------------------------------------------------


class Sentence(Body):
    text: str = Field(min_length=3, max_length=500)


class RuleIn(Body):
    kind: Literal["use", "waste", "price", "vendor", "note"]
    words: str = Field(min_length=1, max_length=300)
    unit: str | None = Field(default=None, max_length=24)
    item: str | None = Field(default=None, max_length=120)
    item_unit: str | None = Field(default=None, max_length=24)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    rate_paise: Paise | None = None
    vendor: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=500)

    def values(self) -> dict[str, Any]:
        return self.model_dump(include=set(RuleIn.model_fields) - {"kind"})


class RuleWrite(RuleIn):
    agree: bool = False


class RuleImpact(RuleIn):
    project_id: uuid.UUID
    rule_id: uuid.UUID | None = None


class Decision(Body):
    status: Literal["agreed", "paused"]


class Comment(Body):
    body: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class NormChange(Body):
    per: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=4)
    rate_paise: Paise | None = None
    on: bool | None = None


class NormIn(Body):
    work: str = Field(min_length=1, max_length=100)
    words: str = Field(min_length=1, max_length=300, pattern=r"[^\s,]")
    unit: str = Field(min_length=1, max_length=24)
    item: str = Field(min_length=1, max_length=120)
    item_unit: str = Field(min_length=1, max_length=24)
    per: Decimal = Field(gt=0, max_digits=12, decimal_places=4)
    rate_paise: Paise = 0
    kind: Literal["main", "consumable"] = "consumable"


@router.get("/rules", dependencies=[RulesLicensed])
def our_rules(ctx: RuleCtx) -> list[dict[str, Any]]:
    return rules.listing(ctx.db)


@router.post("/rules/read", dependencies=[RulesLicensed])
def read_rule(body: Sentence, ctx: RuleCtx) -> dict[str, Any]:
    """A plain sentence as a rule to look over. Nothing is saved."""
    return rules.read_sentence(body.text)


@router.post("/rules/impact", dependencies=[RulesLicensed])
def rule_impact(body: RuleImpact, ctx: RuleCtx) -> dict[str, Any]:
    return rules.impact(
        ctx.db,
        ctx.principal,
        body.project_id,
        body.kind,
        body.values(),
        rule_id=str(body.rule_id) if body.rule_id else None,
    )


@router.post("/rules", status_code=201, dependencies=[RulesLicensed])
def write_rule(body: RuleWrite, ctx: RuleCtx) -> dict[str, Any]:
    return rules.write(ctx.db, ctx.principal, body.kind, body.values(), agree=body.agree)


@router.put("/rules/{rule_id}", dependencies=[RulesLicensed])
def change_rule(rule_id: uuid.UUID, body: RuleIn, ctx: RuleCtx) -> dict[str, Any]:
    return rules.change(ctx.db, ctx.principal, rule_id, body.kind, body.values())


@router.post("/rules/{rule_id}/decision", dependencies=[RulesLicensed])
def decide_rule(rule_id: uuid.UUID, body: Decision, ctx: DecideCtx) -> dict[str, Any]:
    return rules.decide(ctx.db, ctx.principal, rule_id, body.status)


@router.post("/rules/{rule_id}/comments", status_code=201, dependencies=[RulesLicensed])
def comment(rule_id: uuid.UUID, body: Comment, ctx: RuleCtx) -> dict[str, Any]:
    return rules.comment(ctx.db, ctx.principal, rule_id, body.body)


@router.delete("/rules/{rule_id}", status_code=204, dependencies=[RulesLicensed])
def delete_rule(rule_id: uuid.UUID, ctx: RuleCtx) -> None:
    rules.remove(ctx.db, ctx.principal, rule_id)


def _norms(ctx: RequestContext) -> list[dict[str, Any]]:
    return [{k: v for k, v in n.items() if k != "match"} for n in norms.listing(ctx.db)]


def _norms_changed(ctx: RequestContext, what: str) -> list[dict[str, Any]]:
    rules._record(ctx.db, ctx.principal, ctx.principal.org_id, "norms_changed", what)
    service.refresh_all(ctx.db, ctx.principal)
    return _norms(ctx)


@router.get("/norms", dependencies=[RulesLicensed])
def consumption_norms(ctx: RuleCtx) -> list[dict[str, Any]]:
    return _norms(ctx)


@router.post("/norms", status_code=201, dependencies=[RulesLicensed])
def add_norm(body: NormIn, ctx: DecideCtx) -> list[dict[str, Any]]:
    norms.add(ctx.db, ctx.principal, body.model_dump())
    return _norms_changed(ctx, f"{body.item} added for {body.work}")


@router.post("/norms/restore", dependencies=[RulesLicensed])
def restore_norms(ctx: DecideCtx) -> list[dict[str, Any]]:
    norms.restore(ctx.db)
    return _norms_changed(ctx, "standard norms restored")


@router.patch("/norms/{code}", dependencies=[RulesLicensed])
def change_norm(code: str, body: NormChange, ctx: DecideCtx) -> list[dict[str, Any]]:
    norms.change(ctx.db, ctx.principal, code, per=body.per, rate_paise=body.rate_paise, on=body.on)
    return _norms_changed(ctx, code)


@router.delete("/norms/{code}", dependencies=[RulesLicensed])
def remove_norm(code: str, ctx: DecideCtx) -> list[dict[str, Any]]:
    norms.remove(ctx.db, code)
    return _norms_changed(ctx, f"{code} removed")


# -- revisions and extra items ----------------------------------------------------------------


class Extra(Body):
    description: str = Field(min_length=3, max_length=2000)
    unit: str = Field(min_length=1, max_length=24)
    quantity: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    rate_paise: Paise = 0


class RevisionDecision(Body):
    approve: bool
    reason: str | None = Field(default=None, max_length=500)


@router.get("/projects/{project_id}/revisions", dependencies=[RevisionsLicensed])
def list_revisions(project_id: uuid.UUID, ctx: RevisionCtx) -> list[dict[str, Any]]:
    return revisions.listing(ctx.db, ctx.principal, project_id)


@router.post("/projects/{project_id}/revisions", status_code=201, dependencies=[RevisionsLicensed])
async def upload_revision(
    project_id: uuid.UUID, ctx: RaiseCtx, file: Annotated[UploadFile, File()]
) -> dict[str, Any]:
    data = await _read(file)
    return revisions.upload(
        ctx.db, ctx.principal, project_id, filename=file.filename or "Revised BOQ", data=data
    )


@router.post("/projects/{project_id}/extras", status_code=201, dependencies=[RevisionsLicensed])
def add_extra(project_id: uuid.UUID, body: Extra, ctx: RaiseCtx) -> dict[str, Any]:
    return revisions.add_extra(ctx.db, ctx.principal, project_id, **body.model_dump())


@router.post("/revisions/{revision_id}/decision", dependencies=[RevisionsLicensed])
def decide_revision(
    revision_id: uuid.UUID, body: RevisionDecision, ctx: ApproveCtx
) -> dict[str, Any]:
    return revisions.decide(
        ctx.db, ctx.principal, revision_id, approve=body.approve, reason=body.reason
    )


@router.get("/documents/{document_id}/link", dependencies=[Licensed])
def document_link(document_id: uuid.UUID, ctx: AnyCtx) -> dict[str, Any]:
    return {
        "url": download_link(
            ctx.db, document_id, owner_module=service.MODULE, principal=ctx.principal
        )
    }
