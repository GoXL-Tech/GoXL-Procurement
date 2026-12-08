"""AI Gateway endpoints - read-only on purpose.

There is **no endpoint that asks for an AI run**. A screen that wants a tender read or a
comparison described calls the owning module's own route, and that route calls
`ai_gateway.public.submit` after checking its own permission. If the gateway offered a
public submit, any signed-in user of a licensed company could spend the company's AI budget
on any capability, whatever their role - the gateway only knows the company's licence, not
who inside it may use it.

So what is served here is what a screen needs to *show*:

* the catalogue, so a screen can tell whether a capability exists at all and whether the
  answer would be simulated before it offers a button;
* one request's result with its provenance and labels, so a reviewer can see what was
  suggested, by which provider and model, with what confidence and from which page;
* the company's own AI usage and cost, which R-301 requires to be visible.

All three are the company's own rows under RLS. They are open to any user of the company:
there is no permission to hold, because a company seeing what AI was asked in its own name
is not a privilege to be rationed. Cost here is this company's own spend, not pricing.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.core.errors import Forbidden, NotAvailable
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.platform.ai_gateway import service

router = APIRouter(tags=["ai"])


def _buyer(ctx: ContextDep) -> RequestContext:
    """Every capability on offer is a buying company's. A vendor has none."""
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


BuyerCtx = Annotated[RequestContext, Depends(_buyer)]


@router.get("/ai/capabilities")
def list_capabilities(ctx: BuyerCtx) -> dict[str, Any]:
    """What may be asked, and who would answer it today.

    `simulated` and `provider` are the labels a screen must show *before* offering an AI
    button: with no provider configured, the honest button is none at all.
    """
    return {"capabilities": service.catalogue(), "method": service.METHOD}


@router.get("/ai/requests/{request_id}")
def read_request(request_id: uuid.UUID, ctx: BuyerCtx) -> dict[str, Any]:
    """One request: what was suggested, by what, how sure it was and where it came from."""
    found = service.result(ctx.db, request_id)
    if found is None:
        raise NotAvailable()
    return {
        "request_id": str(found.request_id),
        "capability": found.capability,
        "status": found.status,
        "output": found.output,
        "confidences": found.confidences,
        "sources": found.sources,
        "provider": found.provider,
        "model": found.model,
        "prompt_version": found.prompt_version,
        "simulated": found.simulated,
        "method": found.method,
        "note": found.note,
        "latency_ms": found.latency_ms,
        "cost_micro": found.cost_micro,
    }


@router.get("/ai/usage")
def read_usage(ctx: BuyerCtx) -> dict[str, Any]:
    """This company's own AI usage and spend (R-301)."""
    return service.usage(ctx.db, ctx.principal.org_id)
