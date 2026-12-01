"""Material Master endpoints (screen 10): the catalogue, its categories, and a material's
rates and approved quantity on one project.

Reading needs `materials.view`, changing needs `materials.manage`, and both need the
company's `materials.catalogue` licence. A Super Admin holds both permissions by default
(ADR-0016, rule 5).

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
from app.modules.materials import service
from app.modules.materials.public import CAPABILITY
from app.platform.entitlements.public import requires

router = APIRouter(tags=["materials"])

View = Annotated[RequestContext, Depends(requires(CAPABILITY, "materials.view"))]
Manage = Annotated[RequestContext, Depends(requires(CAPABILITY, "materials.manage"))]

Code = Annotated[str, Field(min_length=1, max_length=32)]
ItemCode = Annotated[str, Field(min_length=1, max_length=40)]
Name = Annotated[str, Field(min_length=1, max_length=120)]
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
    except (service.InvalidMaterial, service.ProjectsUnavailable, LookupError) as exc:
        raise _answer(exc) from exc


# -- categories --------------------------------------------------------------------------


class CategoryIn(BaseModel):
    model_config = {"extra": "forbid"}

    code: Code
    name: Name


class CategoryPatch(BaseModel):
    model_config = {"extra": "forbid"}

    name: Name


@router.get("/materials/categories")
def list_categories(ctx: View) -> list[dict[str, Any]]:
    """The company's material categories, by code."""
    return service.list_categories(ctx.db, ctx.principal)


@router.post("/materials/categories", status_code=201)
def create_category(body: CategoryIn, ctx: Manage) -> dict[str, Any]:
    """Add a category of the company's own. No reference list is seeded (BRG-O2)."""
    return _guard(
        lambda: service.create_category(ctx.db, ctx.principal, code=body.code, name=body.name)
    )


@router.patch("/materials/categories/{category_id}")
def update_category(category_id: uuid.UUID, body: CategoryPatch, ctx: Manage) -> dict[str, Any]:
    """Rename a category. The code stays, because records point at it."""
    return _guard(
        lambda: service.update_category(ctx.db, ctx.principal, category_id, name=body.name)
    )


# -- the catalogue -----------------------------------------------------------------------


class ItemIn(BaseModel):
    model_config = {"extra": "forbid"}

    item_code: ItemCode  # BRG-M1: always supplied; nothing generates one
    description: Annotated[str, Field(min_length=1, max_length=300)]
    uom: Annotated[str, Field(min_length=1, max_length=16)]
    specification: Annotated[str | None, Field(default=None, max_length=1000)] = None
    category_id: uuid.UUID | None = None
    hsn_code: Annotated[str | None, Field(default=None, max_length=8)] = None
    approved_brands: Annotated[list[str] | None, Field(default=None, max_length=20)] = None


class ItemPatch(BaseModel):
    """Only the parts that are sent change. The item code never changes."""

    model_config = {"extra": "forbid"}

    description: Annotated[str | None, Field(default=None, min_length=1, max_length=300)] = None
    uom: Annotated[str | None, Field(default=None, min_length=1, max_length=16)] = None
    specification: Annotated[str | None, Field(default=None, max_length=1000)] = None
    category_id: uuid.UUID | None = None
    hsn_code: Annotated[str | None, Field(default=None, max_length=8)] = None
    approved_brands: Annotated[list[str] | None, Field(default=None, max_length=20)] = None


@router.get("/materials/items")
def list_items(
    ctx: View,
    search: Annotated[str | None, Query(max_length=120)] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Status | None = None,
    limit: Annotated[int, Query(ge=1, le=service.MAX_LIMIT)] = service.DEFAULT_LIMIT,
    after_code: Annotated[str | None, Query(max_length=40)] = None,
) -> dict[str, Any]:
    """The catalogue, by item code, with `total` for the count the screen shows.

    `search` matches the item code, the description or the specification. Pass back the
    `next` values for the following page.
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


@router.get("/materials/items/{item_id}")
def get_item(item_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    return _guard(lambda: service.get_item(ctx.db, item_id))


@router.post("/materials/items", status_code=201)
def create_item(body: ItemIn, ctx: Manage) -> dict[str, Any]:
    """Add a material. The item code must be supplied and is used once per company."""
    return _guard(
        lambda: service.create_item(
            ctx.db,
            ctx.principal,
            item_code=body.item_code,
            description=body.description,
            uom=body.uom,
            specification=body.specification,
            category_id=body.category_id,
            hsn_code=body.hsn_code,
            approved_brands=body.approved_brands,
        )
    )


@router.patch("/materials/items/{item_id}")
def update_item(item_id: uuid.UUID, body: ItemPatch, ctx: Manage) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    return _guard(lambda: service.update_item(ctx.db, ctx.principal, item_id, changes))


@router.post("/materials/items/{item_id}/deactivate")
def deactivate_item(item_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Switch a material off. It is never deleted, because other records point at it."""
    return _guard(lambda: service.set_item_status(ctx.db, ctx.principal, item_id, "inactive"))


@router.post("/materials/items/{item_id}/activate")
def activate_item(item_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    return _guard(lambda: service.set_item_status(ctx.db, ctx.principal, item_id, "active"))


# -- a material on a project -------------------------------------------------------------


class ProjectLineIn(BaseModel):
    model_config = {"extra": "forbid"}

    tender_rate_paise: Paise | None = None
    capex_rate_paise: Paise | None = None
    # BRG-M8: a person types this in; the source is always recorded as "manual".
    benchmark_rate_paise: Paise | None = None
    approved_qty: Annotated[str | None, Field(default=None, max_length=24)] = None
    source: Literal["manual", "boq", "import"] = "manual"
    source_ref: Annotated[str | None, Field(default=None, max_length=64)] = None


@router.get("/materials/projects/{project_id}/items")
def list_project_items(project_id: uuid.UUID, ctx: View) -> list[dict[str, Any]]:
    """The materials assigned to one project, with their rates and approved quantity.

    Answers 503 while the projects module is not available, and 403 if the person has no
    access to that project.
    """
    return _guard(lambda: service.list_project_lines(ctx.db, ctx.principal, project_id))


@router.put("/materials/projects/{project_id}/items/{item_id}")
def set_project_item(
    project_id: uuid.UUID, item_id: uuid.UUID, body: ProjectLineIn, ctx: Manage
) -> dict[str, Any]:
    """Assign an existing material to a project, or change its rates and approved quantity
    there. Sending it again updates the same line: one line per material per project."""
    return _guard(
        lambda: service.set_project_line(
            ctx.db,
            ctx.principal,
            project_id=project_id,
            item_id=item_id,
            tender_rate_paise=body.tender_rate_paise,
            capex_rate_paise=body.capex_rate_paise,
            benchmark_rate_paise=body.benchmark_rate_paise,
            approved_qty=body.approved_qty,
            source=body.source,
            source_ref=body.source_ref,
        )
    )
