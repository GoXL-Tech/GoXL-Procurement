"""Public interface of identity: user creation, signup tickets and the authenticator."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException, Request

from app.core.principal import Principal
from app.platform.identity.security import InvalidInput
from app.platform.identity.service import (
    SessionInfo,
    VerifiedContact,
    consume_signup_ticket,
    contact_for_link,
    create_invited_user,
    create_user,
    issue_password_setup,
    org_users_brief,
    resolve_session,
    tenant_users,
    user_status,
    verified_contact,
)

__all__ = [
    "COOKIE",
    "CSRF_HEADER",
    "InvalidInput",
    "SessionAuthenticator",
    "SessionInfo",
    "VerifiedContact",
    "consume_signup_ticket",
    "contact_for_link",
    "create_invited_user",
    "create_user",
    "issue_password_setup",
    "org_users_brief",
    "tenant_users",
    "user_status",
    "verified_contact",
]

COOKIE = "goxl_session"
CSRF_HEADER = "x-goxl-csrf"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

PermissionResolver = Callable[[SessionInfo], frozenset[str]]


def _no_permissions(info: SessionInfo) -> frozenset[str]:
    return frozenset()  # RBAC (Phase 1, PR 5) installs the real resolver


def session_token(request: Request) -> tuple[str | None, bool]:
    """(token, came_from_cookie)."""
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip() or None, False
    return request.cookies.get(COOKIE), True


class SessionAuthenticator:
    """Resolves the session token (Bearer header or HttpOnly cookie) to a Principal.

    Cookie-authenticated state-changing requests must carry the `X-Goxl-Csrf: 1` header;
    browsers do not let cross-site pages set custom headers without a CORS preflight.
    """

    def __init__(self, permissions: PermissionResolver = _no_permissions) -> None:
        self._permissions = permissions

    def session(self, request: Request) -> SessionInfo | None:
        token, from_cookie = session_token(request)
        if not token:
            return None
        csrf_ok = request.headers.get(CSRF_HEADER) == "1"
        if from_cookie and request.method not in SAFE_METHODS and not csrf_ok:
            raise HTTPException(status_code=403, detail="CSRF header required")
        return resolve_session(token)

    def authenticate(self, request: Request) -> Principal | None:
        info = self.session(request)
        if info is None:
            return None
        return Principal(
            user_id=info.user_id,
            org_id=info.org_id,
            org_kind=info.org_kind,
            permissions=self._permissions(info),
        )
