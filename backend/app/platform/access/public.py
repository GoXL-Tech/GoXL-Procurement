"""Public interface of access control."""

from __future__ import annotations

from app.core.db import tenant_session
from app.platform.access.service import (
    SCOPE_TYPES,
    SUPER_ADMIN,
    add_vendor_member,
    assign_initial_super_admin,
    assign_vendor_registrant,
    buyer_role_codes,
    effective_permissions,
    grant_scope,
    in_scope,
    limited_to,
    people_roles,
    revoke_scope,
    role_holders,
    role_names,
    set_user_status,
    user_active,
    user_roles,
)
from app.platform.identity.public import SessionInfo

__all__ = [
    "SCOPE_TYPES",
    "SUPER_ADMIN",
    "add_vendor_member",
    "assign_initial_super_admin",
    "assign_vendor_registrant",
    "buyer_role_codes",
    "effective_permissions",
    "grant_scope",
    "in_scope",
    "limited_to",
    "people_roles",
    "resolve_for_session",
    "revoke_scope",
    "role_holders",
    "role_names",
    "set_user_status",
    "user_active",
    "user_roles",
]


def resolve_for_session(info: SessionInfo) -> frozenset[str]:
    """Permission resolver installed into identity's SessionAuthenticator."""
    with tenant_session(org_id=info.org_id, org_kind=info.org_kind, user_id=info.user_id) as db:
        return effective_permissions(
            db, org_id=info.org_id, org_kind=info.org_kind, user_id=info.user_id
        )
