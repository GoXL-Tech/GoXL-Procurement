"""Approval endpoints: the "My approvals" inbox and actions (screen 17), the raiser's
side, and the Approval Workflow Setup screen (screen 4, Super Admin)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.organisations.public import business_model
from app.platform.workflow import delegations, rules, service

router = APIRouter(tags=["approvals"])

Ladder = Literal["requisition", "order", "payment"]
Preset = Literal["simple", "small_business", "mid_size", "large_enterprise"]
Status = Literal["pending", "clarification", "approved", "rejected", "withdrawn"]
Comment = Annotated[str | None, Field(default=None, max_length=1000)]


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _setup(ctx: ContextDep) -> RequestContext:
    _buyer(ctx)
    if "workflow.setup" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


BuyerCtx = Annotated[RequestContext, Depends(_buyer)]
SetupCtx = Annotated[RequestContext, Depends(_setup)]


def _invalid(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


class ActionIn(BaseModel):
    model_config = {"extra": "forbid"}
    comment: Comment = None


# -- approvers and raisers ------------------------------------------------------------------


@router.get("/approvals/inbox")
def inbox(ctx: BuyerCtx) -> list[dict[str, Any]]:
    """Waiting for me."""
    return service.inbox(ctx.db, ctx.principal)


# -- leave hand-over (founder decision W6) ---------------------------------------------------


class HandOverIn(BaseModel):
    model_config = {"extra": "forbid"}
    from_user_id: uuid.UUID
    to_user_id: uuid.UUID
    starts_on: date
    ends_on: date
    reason: Annotated[str | None, Field(default=None, max_length=500)] = None


@router.post("/approvals/delegations", status_code=201)
def hand_over(body: HandOverIn, ctx: SetupCtx) -> dict[str, Any]:
    """The company hands an absent approver's approvals to someone else for those days."""
    try:
        return delegations.create(ctx.db, ctx.principal, **body.model_dump())
    except delegations.InvalidDelegation as exc:
        raise _invalid(exc) from exc


@router.get("/approvals/delegations")
def hand_overs(ctx: BuyerCtx) -> list[dict[str, Any]]:
    """Every hand-over for whoever sets up approvals; else only one's own (given or held)."""
    mine = None if "workflow.setup" in ctx.principal.permissions else ctx.principal.user_id
    return delegations.listing(ctx.db, user_id=mine)


@router.post("/approvals/delegations/{delegation_id}/cancel")
def cancel_hand_over(delegation_id: uuid.UUID, ctx: SetupCtx) -> dict[str, Any]:
    return delegations.cancel(ctx.db, ctx.principal, delegation_id)


@router.get("/approvals/summary")
def summary(ctx: BuyerCtx, project_id: uuid.UUID | None = None) -> dict[str, int]:
    return service.summary(ctx.db, ctx.principal, project_id)


@router.get("/approvals")
def all_requests(
    ctx: BuyerCtx,
    status: Status | None = None,
    ladder: Ladder | None = None,
    mine: bool = False,
) -> list[dict[str, Any]]:
    """All requests (workflow.view_all), or `mine=true` for the ones I raised."""
    return service.list_requests(ctx.db, ctx.principal, status=status, ladder=ladder, mine=mine)


@router.get("/approvals/rules")
def get_all_rules(
    ctx: BuyerCtx, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> list[dict[str, Any]]:
    """The rule each ladder uses (the project's own, else the company's). Readable by
    everyone in the company, so people can see who will approve their request."""
    return [rules.get_rules(ctx.db, ctx.principal, ladder, project_id) for ladder in rules.LADDERS]


@router.get("/approvals/presets")
def presets(ctx: BuyerCtx) -> list[dict[str, Any]]:
    """The reference presets, as this company's business type gets them (a manufacturer's
    Simple requisition chain has the Engineering Head)."""
    return rules.presets_view(business_model(ctx.db, ctx.principal.org_id))


@router.get("/approvals/settings")
def get_settings(ctx: BuyerCtx) -> dict[str, Any]:
    """Whether requisitions need approval before procurement acts (on by default)."""
    return rules.settings_view(ctx.db, ctx.principal.org_id)


@router.get("/approvals/{request_id}")
def get_request(request_id: uuid.UUID, ctx: BuyerCtx) -> dict[str, Any]:
    return service.get(ctx.db, ctx.principal, request_id)


# -- Approval Workflow Setup (Super Admin) --------------------------------------------------


class BandIn(BaseModel):
    model_config = {"extra": "forbid"}
    up_to_paise: int | None = Field(default=None, gt=0)
    steps: Annotated[list[Annotated[str, Field(max_length=40)]], Field(min_length=1, max_length=12)]


class RulesIn(BaseModel):
    model_config = {"extra": "forbid"}
    bands: Annotated[list[BandIn], Field(min_length=1, max_length=rules.MAX_BANDS)]
    project_id: uuid.UUID | None = None
    # founder decision W5: never allowed; kept so an old client's `false` is still accepted
    same_person_many_steps: Literal[False] = False


@router.put("/approvals/rules/{ladder}")
def put_rules(ladder: Ladder, body: RulesIn, ctx: SetupCtx) -> dict[str, Any]:
    """Save a new version of the company's rule, or of one project's own rule. Requests
    already in progress keep the rule they started with."""
    try:
        return rules.set_rules(
            ctx.db,
            ctx.principal,
            ladder,
            [rules.Band(b.up_to_paise, tuple(b.steps)) for b in body.bands],
            project_id=body.project_id,
            same_person_many_steps=body.same_person_many_steps,
        )
    except rules.InvalidRules as exc:
        raise _invalid(exc) from exc


class SettingsIn(BaseModel):
    model_config = {"extra": "forbid"}
    requisition_approval: bool


@router.put("/approvals/settings")
def put_settings(body: SettingsIn, ctx: SetupCtx) -> dict[str, Any]:
    """Switch "Require approval before procurement acts" on or off. Off: a requisition sent
    from now on goes straight to procurement. Applying a preset switches it back on."""
    return rules.set_requisition_approval(ctx.db, ctx.principal, on=body.requisition_approval)


@router.get("/approvals/rules/{ladder}/history")
def rules_history(
    ladder: Ladder, ctx: SetupCtx, project_id: Annotated[uuid.UUID | None, Query()] = None
) -> list[dict[str, Any]]:
    rules.company_default(ctx.db, ctx.principal.org_id, ladder)
    return rules.history(ctx.db, ladder, project_id)


@router.delete("/approvals/rules/{ladder}/projects/{project_id}", status_code=204)
def revert_project(ladder: Ladder, project_id: uuid.UUID, ctx: SetupCtx) -> None:
    """The project goes back to the company rule."""
    rules.revert_project(ctx.db, ctx.principal, ladder, project_id)


@router.post("/approvals/presets/{preset}")
def apply_preset(preset: Preset, ctx: SetupCtx) -> list[dict[str, Any]]:
    """Replace the company rule of all three ladders with a reference preset."""
    return rules.apply_preset(ctx.db, ctx.principal, preset)


# Declared last: its path would otherwise shadow /approvals/presets/{preset}.
@router.post("/approvals/{request_id}/{action}")
def decide(
    request_id: uuid.UUID,
    action: Literal["approve", "reject", "clarify", "resubmit", "withdraw"],
    body: ActionIn,
    ctx: BuyerCtx,
) -> dict[str, Any]:
    try:
        if action == "resubmit":
            return service.resubmit(ctx.db, ctx.principal, request_id, comment=body.comment)
        if action == "withdraw":
            return service.withdraw(ctx.db, ctx.principal, request_id, reason=body.comment)
        return service.act(ctx.db, ctx.principal, request_id, action, body.comment)
    except service.InvalidRequest as exc:
        raise _invalid(exc) from exc
