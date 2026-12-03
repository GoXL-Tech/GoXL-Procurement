"""Service Master endpoints (screen 10, service side): the catalogue, its categories, and a
service's rates and approved quantity on one project.

Reading needs `services.view`, changing needs `services.manage`, and both need the company's
`services.catalogue` licence. A Super Admin holds both permissions by default (ADR-0016,
rule 5).

Project endpoints answer **503** while the `projects` module is not available: a project id
nobody has checked is never stored.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.errors import Forbidden
from app.core.http import RequestContext
from app.modules.services import service
from app.modules.services.public import CAPABILITY
from app.platform.entitlements.public import requires

router = APIRouter(tags=["services"])

View = Annotated[RequestContext, Depends(requires(CAPABILITY, "services.view"))]
Manage = Annotated[RequestContext, Depends(requires(CAPABILITY, "services.manage"))]

Code = Annotated[str, Field(min_length=1, max_length=32)]
ServiceCode = Annotated[str, Field(min_length=1, max_length=40)]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Title = Annotated[str, Field(min_length=1, max_length=200)]
Unit = Annotated[str, Field(min_length=1, max_length=16)]
Status = Literal["active", "inactive"]
Paise = Annotated[int, Field(ge=0)]


def _answer(exc: Exception) -> HTTPException:
    """Turn a service refusal into the right answer for the caller."""
    if isinstance(exc, service.ProjectsUnavailable):
        # Not the caller's mistake: a module this one needs is not there yet.
        return HTTPException(503, str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(404, "Not found")
    return HTTPException(422, str(exc))


def _guard[T](call: Callable[[], T]) -> T:
    """Run a service call and turn its refusals into answers the caller understands."""
    try:
        return call()
    except service.NoProjectAccess as exc:
        raise Forbidden(str(exc)) from exc
    except (service.InvalidService, service.ProjectsUnavailable, LookupError) as exc:
        raise _answer(exc) from exc


# -- categories --------------------------------------------------------------------------


class CategoryIn(BaseModel):
    model_config = {"extra": "forbid"}

    code: Code
    name: Name


class CategoryPatch(BaseModel):
    model_config = {"extra": "forbid"}

    name: Name


@router.get("/services/categories")
def list_categories(ctx: View) -> list[dict[str, Any]]:
    """The company's service categories, by code."""
    return service.list_categories(ctx.db, ctx.principal)


@router.post("/services/categories", status_code=201)
def create_category(body: CategoryIn, ctx: Manage) -> dict[str, Any]:
    """Add a category of the company's own. No reference list is seeded (BRG-O2)."""
    return _guard(
        lambda: service.create_category(ctx.db, ctx.principal, code=body.code, name=body.name)
    )


@router.patch("/services/categories/{category_id}")
def update_category(category_id: uuid.UUID, body: CategoryPatch, ctx: Manage) -> dict[str, Any]:
    """Rename a category. The code stays, because records point at it."""
    return _guard(
        lambda: service.update_category(ctx.db, ctx.principal, category_id, name=body.name)
    )


# -- the catalogue -----------------------------------------------------------------------


class ServiceIn(BaseModel):
    model_config = {"extra": "forbid"}

    service_code: ServiceCode  # BRG-M1: always supplied; nothing generates one
    title: Title
    unit: Unit
    scope_of_work: Annotated[str | None, Field(default=None, max_length=4000)] = None
    category_id: uuid.UUID | None = None
    sac_code: Annotated[str | None, Field(default=None, max_length=8)] = None


class ServicePatch(BaseModel):
    """Only the parts that are sent change. The service code never changes."""

    model_config = {"extra": "forbid"}

    title: Annotated[str | None, Field(default=None, min_length=1, max_length=200)] = None
    unit: Annotated[str | None, Field(default=None, min_length=1, max_length=16)] = None
    scope_of_work: Annotated[str | None, Field(default=None, max_length=4000)] = None
    category_id: uuid.UUID | None = None
    sac_code: Annotated[str | None, Field(default=None, max_length=8)] = None


@router.get("/services/items")
def list_items(
    ctx: View,
    search: Annotated[str | None, Query(max_length=120)] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Status | None = None,
    limit: Annotated[int, Query(ge=1, le=service.MAX_LIMIT)] = service.DEFAULT_LIMIT,
    after_code: Annotated[str | None, Query(max_length=40)] = None,
) -> dict[str, Any]:
    """The catalogue, by service code, with `total` for the count the screen shows.

    `search` matches the service code, the title or the scope of work. Pass back the `next`
    values for the following page.
    """
    return service.list_items(
        ctx.db,
        ctx.principal,
        search=search,
        category_id=category_id,
        status=status,
        limit=limit,
        after_code=after_code,
    )


@router.get("/services/items/{item_id}")
def get_item(item_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    return _guard(lambda: service.get_item(ctx.db, item_id))


@router.post("/services/items", status_code=201)
def create_item(body: ServiceIn, ctx: Manage) -> dict[str, Any]:
    """Add a service. The code must be supplied and is used once per company."""
    return _guard(
        lambda: service.create_item(
            ctx.db,
            ctx.principal,
            service_code=body.service_code,
            title=body.title,
            unit=body.unit,
            scope_of_work=body.scope_of_work,
            category_id=body.category_id,
            sac_code=body.sac_code,
        )
    )


@router.patch("/services/items/{item_id}")
def update_item(item_id: uuid.UUID, body: ServicePatch, ctx: Manage) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    return _guard(lambda: service.update_item(ctx.db, ctx.principal, item_id, changes))


@router.post("/services/items/{item_id}/deactivate")
def deactivate_item(item_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Switch a service off. It is never deleted, because other records point at it."""
    return _guard(lambda: service.set_item_status(ctx.db, ctx.principal, item_id, "inactive"))


@router.post("/services/items/{item_id}/activate")
def activate_item(item_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    return _guard(lambda: service.set_item_status(ctx.db, ctx.principal, item_id, "active"))


# -- a service on a project --------------------------------------------------------------


class ProjectLineIn(BaseModel):
    model_config = {"extra": "forbid"}

    tender_rate_paise: Paise | None = None
    capex_rate_paise: Paise | None = None
    approved_qty: Annotated[str | None, Field(default=None, max_length=24)] = None
    source: Literal["manual", "boq", "import"] = "manual"
    source_ref: Annotated[str | None, Field(default=None, max_length=64)] = None


@router.get("/services/projects/{project_id}/items")
def list_project_items(project_id: uuid.UUID, ctx: View) -> list[dict[str, Any]]:
    """The services on one project, with their rates and approved quantity.

    Answers 503 while the projects module is not available, and 403 if the person has no
    access to that project. No approved-scope value or balance is worked out (BRG-M6).
    """
    return _guard(lambda: service.list_project_lines(ctx.db, ctx.principal, project_id))


@router.put("/services/projects/{project_id}/items/{item_id}")
def set_project_item(
    project_id: uuid.UUID, item_id: uuid.UUID, body: ProjectLineIn, ctx: Manage
) -> dict[str, Any]:
    """Put an existing service on a project, or change its rates and approved quantity
    there. Sending it again updates the same line: one line per service per project."""
    return _guard(
        lambda: service.set_project_line(
            ctx.db,
            ctx.principal,
            project_id=project_id,
            item_id=item_id,
            tender_rate_paise=body.tender_rate_paise,
            capex_rate_paise=body.capex_rate_paise,
            approved_qty=body.approved_qty,
            source=body.source,
            source_ref=body.source_ref,
        )
    )
