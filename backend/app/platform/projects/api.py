"""Project endpoints: Projects & Budget (screen 7), Department Views (screen 9) and the
team half of Project Teams (screen 8).

The setup wizard, the BOQ and the CAPEX plan are `capex`; this module keeps the project,
its departments and who is on it.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.projects import service

router = APIRouter(prefix="/projects", tags=["projects"])

BusinessModel = Literal["epc", "civil_infrastructure", "manufacturing_capex", "other"]
Status = Literal["draft", "active", "on_hold", "closed"]


def _buyer(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


def _viewer(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if not {"projects.view", "projects.view_all"} & set(ctx.principal.permissions):
        raise Forbidden()
    return ctx


def _manager(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "projects.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


def _team_manager(ctx: Annotated[RequestContext, Depends(_buyer)]) -> RequestContext:
    if "projects.team.manage" not in ctx.principal.permissions:
        raise Forbidden()
    return ctx


ViewerCtx = Annotated[RequestContext, Depends(_viewer)]
ManagerCtx = Annotated[RequestContext, Depends(_manager)]
TeamCtx = Annotated[RequestContext, Depends(_team_manager)]


class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    business_model: BusinessModel
    client: str | None = Field(default=None, max_length=200)
    contract_value_paise: int | None = Field(default=None, ge=0)
    duration_months: int | None = Field(default=None, gt=0, le=600)
    start_date: date | None = None
    state: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=255)


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    client: str | None = Field(default=None, max_length=200)
    contract_value_paise: int | None = Field(default=None, ge=0)
    duration_months: int | None = Field(default=None, gt=0, le=600)
    start_date: date | None = None
    state: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=255)


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status


class DepartmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None  # of a department that is there already, also when renamed
    name: str = Field(min_length=1, max_length=100)
    head_user_id: uuid.UUID | None = None
    capex_share_bp: int = Field(ge=0, le=service.FULL_SHARE_BP)


class DepartmentsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    departments: list[DepartmentIn] = Field(max_length=50)


class MemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    project_role: str = Field(min_length=1, max_length=32)


def _view(project: service.ProjectInfo) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "code": project.code,
        "name": project.name,
        "business_model": project.business_model,
        "status": project.status,
        "client": project.client,
        "contract_value_paise": project.contract_value_paise,
        "duration_months": project.duration_months,
        "start_date": project.start_date.isoformat() if project.start_date else None,
        "state": project.state,
        "location": project.location,
    }


def _department_view(d: service.DepartmentInfo) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "project_id": str(d.project_id),
        "name": d.name,
        "head_user_id": str(d.head_user_id) if d.head_user_id else None,
        "capex_share_bp": d.capex_share_bp,
    }


@router.get("")
def list_projects(
    ctx: ViewerCtx, status: Annotated[Status | None, Query()] = None
) -> list[dict[str, Any]]:
    return [_view(p) for p in service.listing(ctx.db, ctx.principal, status=status)]


@router.get("/mine")
def my_projects(ctx: Annotated[RequestContext, Depends(_buyer)]) -> list[dict[str, Any]]:
    """The names of my projects and of their departments, for the drop-downs of the other
    modules. People who raise requisitions or receive goods need these without holding
    `projects.view`, so nothing here says more than what the project is called."""
    mine = service.listing(ctx.db, ctx.principal)
    return [
        {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "status": p.status,
            "business_model": p.business_model,
            "departments": [
                {"id": str(d.id), "name": d.name} for d in service.departments(ctx.db, p.id)
            ],
        }
        for p in mine
    ]


@router.post("", status_code=201)
def create_project(body: ProjectIn, ctx: ManagerCtx) -> dict[str, Any]:
    return _view(service.create(ctx.db, ctx.principal, **body.model_dump()))


@router.get("/{project_id}")
def read_project(project_id: uuid.UUID, ctx: ViewerCtx) -> dict[str, Any]:
    project = service.require_visible(ctx.db, ctx.principal, project_id)
    view = _view(project)
    view["capex_share_total_bp"] = service.total_share_bp(ctx.db, project_id)
    return view


@router.patch("/{project_id}")
def edit_project(project_id: uuid.UUID, body: ProjectPatch, ctx: ManagerCtx) -> dict[str, Any]:
    service.require_visible(ctx.db, ctx.principal, project_id)
    changes = body.model_dump(exclude_unset=True)
    return _view(service.update(ctx.db, ctx.principal, project_id, changes))


@router.post("/{project_id}/status")
def change_status(project_id: uuid.UUID, body: StatusIn, ctx: ManagerCtx) -> dict[str, Any]:
    service.require_visible(ctx.db, ctx.principal, project_id)
    return _view(service.set_status(ctx.db, ctx.principal, project_id, body.status))


@router.get("/{project_id}/departments")
def list_departments(project_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    service.require_visible(ctx.db, ctx.principal, project_id)
    return [_department_view(d) for d in service.departments(ctx.db, project_id)]


@router.put("/{project_id}/departments")
def put_departments(
    project_id: uuid.UUID, body: DepartmentsIn, ctx: ManagerCtx
) -> list[dict[str, Any]]:
    service.require_visible(ctx.db, ctx.principal, project_id)
    rows = [d.model_dump() for d in body.departments]
    return [
        _department_view(d)
        for d in service.set_departments(ctx.db, ctx.principal, project_id, rows)
    ]


@router.get("/{project_id}/team")
def read_team(project_id: uuid.UUID, ctx: ViewerCtx) -> list[dict[str, Any]]:
    service.require_visible(ctx.db, ctx.principal, project_id)
    return [
        {
            "user_id": str(m["user_id"]),
            "project_role": m["project_role"],
            "assigned_at": m["assigned_at"].isoformat(),
        }
        for m in service.team(ctx.db, project_id)
    ]


@router.post("/{project_id}/team", status_code=204)
def add_member(project_id: uuid.UUID, body: MemberIn, ctx: TeamCtx) -> None:
    service.require_visible(ctx.db, ctx.principal, project_id)
    service.assign(
        ctx.db,
        ctx.principal,
        project_id=project_id,
        user_id=body.user_id,
        project_role=body.project_role,
    )


@router.delete("/{project_id}/team/{user_id}/{project_role}", status_code=204)
def drop_member(project_id: uuid.UUID, user_id: uuid.UUID, project_role: str, ctx: TeamCtx) -> None:
    service.require_visible(ctx.db, ctx.principal, project_id)
    service.remove(
        ctx.db, ctx.principal, project_id=project_id, user_id=user_id, project_role=project_role
    )
