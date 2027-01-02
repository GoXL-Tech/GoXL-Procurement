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

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.core.errors import Forbidden
from app.core.http import RequestContext
from app.modules.services import boq, imports, ledger, service, sheets
from app.modules.services import events as _events  # noqa: F401 - registers the handler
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
    except (
        service.InvalidService,
        service.ProjectsUnavailable,
        sheets.InvalidSheet,
        ledger.InvalidMovement,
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
    project_id: uuid.UUID | None = None,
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
        project_id=project_id,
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


# -- the project's BOQ lines waiting for a person --------------------------------------------


class ProposalIn(BaseModel):
    """Which service the BOQ line is: `item_id` of one in the Master, or `new_code` to add it."""

    item_id: uuid.UUID | None = None
    new_code: Annotated[str, Field(min_length=1, max_length=40)] | None = None


@router.get("/services/boq-proposals")
def boq_proposals(
    ctx: View,
    project_id: uuid.UUID,
    status: Literal["pending", "accepted", "dismissed", "all"] = "pending",
) -> list[dict[str, Any]]:
    """BOQ lines the Master could not place by their code, for a person to decide."""
    wanted = None if status == "all" else status
    return _guard(lambda: boq.listing(ctx.db, ctx.principal, project_id, wanted))


@router.post("/services/boq-proposals/accept-all")
def accept_all_boq_proposals(project_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Add every waiting line that carries a suggested code, with that code."""
    return _guard(lambda: boq.accept_all(ctx.db, ctx.principal, project_id))


@router.post("/services/boq-proposals/{proposal_id}/accept")
def accept_boq_proposal(proposal_id: uuid.UUID, body: ProposalIn, ctx: Manage) -> dict[str, Any]:
    return _guard(
        lambda: boq.accept(
            ctx.db, ctx.principal, proposal_id, item_id=body.item_id, new_code=body.new_code
        )
    )


@router.post("/services/boq-proposals/{proposal_id}/dismiss")
def dismiss_boq_proposal(proposal_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    return _guard(lambda: boq.dismiss(ctx.db, ctx.principal, proposal_id))


# -- how much has been awarded -----------------------------------------------------------


@router.get("/services/projects/{project_id}/items/{item_id}/quantities")
def item_quantities(project_id: uuid.UUID, item_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    """Awarded, cancelled and net awarded for one service on one project, with the
    movements behind those totals.

    Filled from what the Service Orders module reports; until that module exists every
    total is zero. **No balance to award and no approved-scope value is worked out**: which
    rate they use is still open (BRG-M6, BRG-O1).
    """

    def read() -> dict[str, Any]:
        service.ensure_project(ctx.db, ctx.principal, project_id)
        line = service.find_line_id(ctx.db, project_id, item_id)
        return {
            "project_id": str(project_id),
            "item_id": str(item_id),
            "totals": ledger.quantities(ctx.db, line),
            "movements": ledger.movements(ctx.db, line),
        }

    return _guard(read)


# -- bulk import -------------------------------------------------------------------------


@router.get("/services/imports/columns")
def import_columns(ctx: View) -> dict[str, list[str]]:
    """The columns a sheet may contain, so the screen can offer a template."""
    return {kind: list(imports.columns_for(kind)) for kind in imports.KINDS}


@router.get("/services/imports")
def list_imports(
    ctx: View, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[dict[str, Any]]:
    """The company's recent uploads, newest first."""
    return imports.recent(ctx.db, limit=limit)


@router.get("/services/imports/{import_id}")
def get_import(import_id: uuid.UUID, ctx: View) -> dict[str, Any]:
    """One upload: its counts, the rows that passed and the report of those that did not."""
    return _guard(lambda: imports.get(ctx.db, import_id))


@router.post("/services/imports", status_code=201)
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


@router.post("/services/imports/{import_id}/confirm")
def confirm_import(import_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Step 2: apply the rows that passed. An upload can be decided only once."""
    return _guard(lambda: imports.confirm(ctx.db, ctx.principal, import_id))


@router.post("/services/imports/{import_id}/cancel")
def cancel_import(import_id: uuid.UUID, ctx: Manage) -> dict[str, Any]:
    """Throw the upload away. Nothing was applied, so nothing has to be undone."""
    return _guard(lambda: imports.cancel(ctx.db, ctx.principal, import_id))
