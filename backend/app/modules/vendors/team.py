"""Several users per vendor company.

The person who registers (or claims) a vendor account is its Vendor Admin. A Vendor Admin
(`vendors.team.manage`) adds colleagues — they receive a set-password link by email, like
a claim link — and disables or re-enables them. Every vendor user can work in the Vendor
Portal (Vendor role); only Vendor Admins manage the team. Nobody can disable themselves.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.access.public import add_vendor_member, set_user_status, user_roles
from app.platform.identity.public import create_invited_user, issue_password_setup, tenant_users

INVITE_LINK_TTL_MINUTES = 7 * 24 * 60


@dataclass(frozen=True)
class AddedMember:
    user_id: uuid.UUID
    email: str
    token: str  # delivered by email only


def team(db: Session) -> list[dict[str, Any]]:
    """Users of this vendor company (RLS: own organisation only) with their roles."""
    out = []
    for user in tenant_users(db):
        roles = sorted(user_roles(db, user["user_id"]))  # type: ignore[arg-type]
        out.append({**user, "roles": roles, "admin": "vendor_admin" in roles})
    return out


def add_member(
    db: Session, actor: Principal, *, full_name: str, email: str, admin: bool
) -> AddedMember:
    user_id = create_invited_user(db, org_id=actor.org_id, full_name=full_name, email=email)
    add_vendor_member(db, actor, user_id=user_id, admin=admin)
    token = issue_password_setup(
        db, user_id=user_id, org_id=actor.org_id, ttl_minutes=INVITE_LINK_TTL_MINUTES
    )
    return AddedMember(user_id, email, token)


def set_status(
    db: Session, actor: Principal, *, user_id: uuid.UUID, status: str, reason: str | None
) -> None:
    """Disable (signs the person out at once) or re-enable a colleague. Audited."""
    set_user_status(db, actor, user_id=user_id, status=status, reason=reason)
