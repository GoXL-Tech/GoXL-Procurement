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
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.core.errors import Forbidden
from app.core.http import RequestContext
from app.modules.materials import boq, imports, ledger, opening, service, sheets
from app.modules.materials import events as _events  # noqa: F401 - registers the handler
from app.modules.materials.public import CAPABILITY, PRICE_HISTORY
from app.platform.entitlements.public import requires

router = APIRouter(tags=["materials"])

View = Annotated[RequestContext, Depends(requires(CAPABILITY, "materials.view"))]
Manage = Annotated[RequestContext, Depends(requires(CAPABILITY, "materials.manage"))]
# The purchase price history is a licence of its own, and off unless a company buys it.
Prices = Annotated[RequestContext, Depends(requires(PRICE_HISTORY, "materials.view"))]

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
    except (
        service.InvalidMaterial,
        service.ProjectsUnavailable,
        ledger.InvalidMovement,
        sheets.InvalidSheet,
        LookupError,
    ) as exc:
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


class OpeningIn(BaseModel):
    model_config = {"extra": "forbid"}

    ordered_qty: Annotated[Decimal, Field(ge=0, le=10**12)]
    value_paise: Annotated[int, Field(ge=0, le=10**15)]


@router.put("/materials/projects/{project_id}/items/{item_id}/opening")
def set_opening(
    project_id: uuid.UUID, item_id: uuid.UUID, body: OpeningIn, ctx: Manage
) -> dict[str, Any]:
    """What the project had ordered of it before this system was used, and its value ex-GST."""
    return _guard(
        lambda: opening.set_opening(
            ctx.db,
            ctx.principal,
            project_id,
            item_id,
            ordered_qty=body.ordered_qty,
            value_paise=body.value_paise,
        )
    )


# -- the project's BOQ lines waiting for a person --------------------------------------------


class ProposalIn(BaseModel):
    """Which material the BOQ line is: `item_id` of one in the Master, or `new_code` to add it."""

    item_id: uuid.UUID | None = None
    new_code: ItemCode | None = None


@router.get("/materials/boq-proposals")
def boq_proposals(
    ctx: View,
    project_id: uuid.UUID,
    status: Literal["pending", "accepted", "dismissed", "all"] = "pending",
) -> list[dict[str, Any]]:
    """BOQ lines the Master could not place by their code, for a person to decide."""
    wanted = None if status == "all" else status
    return _guard(lambda: boq.listing(ctx.db, ctx.principal, project_id, wanted))


@router.post("/materials/boq-proposals/accept-all")
def accept_all_boq_proposals(project_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Add every waiting line that carries a suggested code, with that code."""
    return _guard(lambda: boq.accept_all(ctx.db, ctx.principal, project_id))


@router.post("/materials/boq-proposals/{proposal_id}/accept")
def accept_boq_proposal(proposal_id: uuid.UUID, body: ProposalIn, ctx: Manage) -> dict[str, Any]:
    return _guard(
        lambda: boq.accept(
            ctx.db, ctx.principal, proposal_id, item_id=body.item_id, new_code=body.new_code
        )
    )


@router.post("/materials/boq-proposals/{proposal_id}/dismiss")
def dismiss_boq_proposal(proposal_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    return _guard(lambda: boq.dismiss(ctx.db, ctx.principal, proposal_id))


# -- how much has been ordered, and what it has cost -------------------------------------


@router.get("/materials/projects/{project_id}/items/{item_id}/quantities")
def item_quantities(project_id: uuid.UUID, item_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    """Ordered, received, cancelled and awaiting delivery for one material on one project.

    Filled from what the purchase-order and goods-receipt modules report; until they exist
    every total is zero. No remaining-budget figure is worked out (BRG-M6).
    """

    def read() -> dict[str, Any]:
        service.ensure_project(ctx.db, ctx.principal, project_id)
        line = service.project_line_id(ctx.db, project_id, item_id)
        return {
            "project_id": str(project_id),
            "item_id": str(item_id),
            "totals": ledger.quantities(ctx.db, line),
            "movements": ledger.movements(ctx.db, line),
        }

    return _guard(read)


@router.get("/materials/items/{item_id}/prices")
def item_prices(
    item_id: uuid.UUID,
    ctx: Prices,
    limit: Annotated[int, Query(ge=1, le=ledger.MAX_PRICE_PAGE)] = ledger.PRICE_PAGE,
) -> dict[str, Any]:
    """What this material has cost, newest first, with the last, lowest, highest and
    average rate. Needs the separate `materials.price_history` licence.

    Only prices from orders raised inside the suite are ever stored (BRG-M7).
    """

    def read() -> dict[str, Any]:
        service.get_item(ctx.db, item_id)  # this company's material, or 404
        return ledger.price_history(ctx.db, item_id, limit=limit)

    return _guard(read)


# -- bulk upload -------------------------------------------------------------------------


@router.get("/materials/imports/columns")
def import_columns(ctx: View) -> dict[str, list[str]]:
    """The columns a sheet may contain, so the screen can offer a template."""
    return {kind: list(imports.columns_for(kind)) for kind in imports.KINDS}


@router.get("/materials/imports")
def list_imports(
    ctx: View, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[dict[str, Any]]:
    """The company's recent uploads, newest first."""
    return imports.recent(ctx.db, limit=limit)


@router.get("/materials/imports/{import_id}")
def get_import(import_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    """One upload: its counts, the rows that passed and the report of those that did not."""
    return _guard(lambda: imports.get(ctx.db, import_id))


@router.post("/materials/imports", status_code=201)
async def upload_sheet(
    ctx: Manage,
    file: Annotated[UploadFile, File()],
    kind: Annotated[Literal["items", "project_lines"], Form()] = "items",
    project_id: Annotated[uuid.UUID | None, Form()] = None,
) -> dict[str, Any]:
    """Step 1: check a CSV or Excel sheet. **Nothing is saved to the catalogue yet.**

    The reply says how many rows passed, which rows did not and why. Confirm it to apply
    the rows that passed, or cancel it to throw it away. A sheet of project rates needs a
    project, and that goes through the usual project check (503 while the projects module
    is not available).
    """
    data = await file.read()
    return _guard(
        lambda: imports.check(
            ctx.db,
            ctx.principal,
            kind=kind,
            filename=file.filename or "upload.csv",
            data=data,
            project_id=project_id,
        )
    )


@router.post("/materials/imports/{import_id}/confirm")
def confirm_import(import_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Step 2: apply the rows that passed. An upload can be decided only once."""
    return _guard(lambda: imports.confirm(ctx.db, ctx.principal, import_id))


@router.post("/materials/imports/{import_id}/cancel")
def cancel_import(import_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Throw the upload away. Nothing was applied, so nothing has to be undone."""
    return _guard(lambda: imports.cancel(ctx.db, ctx.principal, import_id))
