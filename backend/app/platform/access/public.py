"""Public interface of access control."""

from __future__ import annotations

from app.core.db import tenant_session
from app.platform.access.service import (
    SCOPE_TYPES,
    SUPER_ADMIN,
    assign_initial_super_admin,
    assign_vendor_registrant,
    effective_permissions,
    in_scope,
)
from app.platform.identity.public import SessionInfo

__all__ = [
    "SCOPE_TYPES",
    "SUPER_ADMIN",
    "assign_initial_super_admin",
    "assign_vendor_registrant",
    "effective_permissions",
    "in_scope",
    "resolve_for_session",
]


def resolve_for_session(info: SessionInfo) -> frozenset[str]:
    """Permission resolver installed into identity's SessionAuthenticator."""
    with tenant_session(org_id=info.org_id, org_kind=info.org_kind, user_id=info.user_id) as db:
        return effective_permissions(
            db, org_id=info.org_id, org_kind=info.org_kind, user_id=info.user_id
        )
