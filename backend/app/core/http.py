"""Request-level dependencies: authenticated principal and tenant-scoped session."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.db import remember_reads, tenant_session
from app.core.errors import Forbidden, NotAvailable, Unauthenticated
from app.core.principal import Authenticator, Principal


def get_principal(request: Request) -> Principal:
    authenticator: Authenticator = request.app.state.authenticator
    principal = authenticator.authenticate(request)
    if principal is None:
        raise Unauthenticated()
    return principal


@dataclass(frozen=True, slots=True)
class RequestContext:
    principal: Principal
    db: Session


def get_context(
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
) -> Iterator[RequestContext]:
    with tenant_session(
        org_id=principal.org_id, org_kind=principal.org_kind, user_id=principal.user_id
    ) as db:
        if request.method in ("GET", "HEAD"):
            remember_reads(db)
        yield RequestContext(principal=principal, db=db)


ContextDep = Annotated[RequestContext, Depends(get_context)]


def requires_platform(permission: str) -> Callable[..., RequestContext]:
    """Route dependency for provider-level endpoints (Platform Administrator).

    Tenants get 404 so platform endpoints are not disclosed; platform users without the
    permission get 403.
    """

    def dependency(ctx: ContextDep) -> RequestContext:
        if not ctx.principal.is_platform:
            raise NotAvailable()
        if permission not in ctx.principal.permissions:
            raise Forbidden()
        return ctx

    return dependency
