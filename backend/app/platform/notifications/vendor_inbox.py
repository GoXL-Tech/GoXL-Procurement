"""Putting a buying company's reminder into a vendor's own inbox.

A vendor is its own organisation, so its people are not in the buying company. The reminder
is written in the vendor's own tenant context, to its active team, and the buying company's
context is put back afterwards. The buying company's Sent Log keeps its own row for it.

Only a vendor the company really works with can be written to (the vendor directory the
composition root registers); without that directory nobody can be verified and nothing is
sent.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.db import set_tenant_context
from app.core.errors import NotAvailable
from app.core.principal import OrgKind, Principal, SystemPrincipal
from app.platform.access.public import role_holders
from app.platform.identity.public import tenant_users
from app.platform.notifications import events as ev
from app.platform.notifications import service
from app.platform.notifications.clock import business_day
from app.platform.notifications.ports import vendor_directory

VENDOR_TEAM_ROLES = ("vendor_admin", "vendor")


def active_team(db: Session, roles: tuple[str, ...] = VENDOR_TEAM_ROLES) -> list[uuid.UUID]:
    """Active users of the company in context holding any of these roles.

    A disabled user, or a role nobody holds, simply yields nobody; a recipient is never
    invented and never taken from anywhere but identity and access.
    """
    active = {row["user_id"] for row in tenant_users(db) if row.get("status") == "active"}
    wanted: list[uuid.UUID] = []
    for role in roles:
        for user_id in role_holders(db, role):
            if user_id in active and user_id not in wanted:
                wanted.append(user_id)
    return wanted


def tell_vendor(
    db: Session, sender: Principal | SystemPrincipal, event: ev.ReminderEvent, vendor_id: str
) -> str | None:
    """Write the reminder to the vendor's team. None when it is in their inbox (today's
    repeat included), else why nobody could be told."""
    try:
        vendor = uuid.UUID(vendor_id)
    except ValueError:
        return "unknown vendor"
    try:
        known = vendor_directory(db, sender.org_id) or []
    except NotAvailable:  # the company does not have Vendor Management
        known = []
    if vendor not in known:
        return "this is not a vendor your company works with"
    set_tenant_context(db, org_id=vendor, org_kind=OrgKind.VENDOR, user_id=None)
    try:
        team = active_team(db)
        for user_id in team:
            service.create(
                db,
                org_id=vendor,
                recipient_user_id=user_id,
                source_module="notifications",
                event_type=event.kind,
                title=event.title[:200],
                body=event.message[:2000],
                kind="action",
                subject_type=event.kind,
                subject_id=(event.reference or event.key)[:64],
                link_path=event.vendor_link_path,
                dedupe_key=f"{event.key}:{business_day().isoformat()}"[:200],
            )
    except service.InvalidNotification as exc:
        return str(exc)[:300]
    finally:
        set_tenant_context(
            db,
            org_id=sender.org_id,
            org_kind=OrgKind.BUYER,
            user_id=sender.user_id if isinstance(sender, Principal) else None,
        )
    return None if team else "nobody in the vendor's team is active"
