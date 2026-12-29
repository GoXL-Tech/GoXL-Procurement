"""Automatic certificate-expiry reminders for vendors, in their own Vendor Portal inbox.

Founder decision V10 gives a vendor's own team a reminder a month before one of its
certificates expires. The Vendors module (Aarya) already works out **which** documents
those are and **when**: the 30-day window, weekly until the last seven days and daily
after that, the high priority inside those seven days, and the Indian business day. None
of that is repeated or second-guessed here. This module only carries her answer to the
people who should read it.

**Why a job, and why per buying company.** Only a buyer organisation holds entitlements
(`entitlements.service`: "only buyer organisations hold entitlements"), so a job can never
be run for a vendor organisation — `jobs.run_job` would refuse it. The job therefore runs
for a **buying company**, under that company's `vendors.management` licence, and visits
each vendor it works with in turn: into the vendor's own tenant context, ask the
Notification Center's ordinary scan what that vendor needs to be told, write the alerts to
that vendor's own team, and put the buyer's context back.

**What it does not do.** It does not send the buying company's own reminders; those are
still sent by a person with `notifications.send` from the Notification Center, unchanged.
It writes no row in `notification_deliveries`: that log is the buying company's record of
what **it** sent, and these alerts are not that. It makes no other event type automatic.

**When it runs.** Every day at 09:00 India time, for every active buying company with the
licence, by the suite's scheduler (`python -m app.cli run-scheduler`, `docs/implementation/
scheduler.md`). A company that switched **Automatic reminders** off in its Rules
(`auto_scan`) is left out: nothing goes to its vendors on its behalf by itself.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import set_tenant_context
from app.core.principal import OrgKind, Principal
from app.platform.access.public import role_holders
from app.platform.audit.public import record
from app.platform.identity.public import tenant_users
from app.platform.jobs.public import Daily, each_company, job
from app.platform.notifications import events, rules
from app.platform.notifications.ports import vendor_directory, vendor_directory_available
from app.platform.notifications.public import notify_many

MODULE = "notifications"
JOB = "notifications.vendor_doc_expiry"
# The licence that owns vendor documents. Checked against the buying company by the job
# runner before the handler is entered, and never taken from the payload.
CAPABILITY = "vendors.management"
EVENT = "vendor_doc_expiry"
WHEN = Daily(at="09:00")  # India time
# Aarya's source addresses the vendor's own team by these two roles.
VENDOR_TEAM_ROLES = ("vendor_admin", "vendor")

# A person with no name in a reminder is still a person: the scan runs with no acting user.
NOBODY = uuid.UUID(int=0)


def _active_team(db: Session, roles: tuple[str, ...]) -> list[uuid.UUID]:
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


def _remind_one_vendor(db: Session, vendor_org_id: uuid.UUID) -> int:
    """Alert this vendor's team about its own expiring documents. Returns how many
    people were alerted. Must be called with the vendor's tenant context already set."""
    acting = Principal(user_id=NOBODY, org_id=vendor_org_id, org_kind=OrgKind.VENDOR)
    # The ordinary scan. In a vendor's context Aarya's source answers with that vendor's
    # own documents only, addressed to its own team: her rules, unchanged.
    due = events.collect(db, acting, kinds=[EVENT])
    if not due:
        return 0
    team = _active_team(db, VENDOR_TEAM_ROLES)
    if not team:
        return 0  # nobody active to tell

    alerted = 0
    for event, _channels in due:
        if event.kind != EVENT:
            continue  # a source must not answer for an event that was not asked for
        # Only the vendor's own team is ever written to, whatever the event says: the
        # recipients Aarya names are roles inside this very company.
        created = notify_many(
            db,
            org_id=vendor_org_id,
            recipient_user_ids=team,
            source_module=MODULE,
            event_type=EVENT,
            kind="action" if event.priority == "high" else "info",
            title=event.title[:200],
            body=event.message[:2000],
            subject_type="vendor_document",
            subject_id=(event.reference or event.key)[:64],
            link_path="/portal/documents",
            # Aarya's key already carries the document and the Indian business day, so the
            # same reminder on the same day reaches a person once, however often this runs.
            dedupe_key=event.key[:200],
        )
        alerted += len(created)
    return alerted


@job(JOB, capability=CAPABILITY)
def remind_vendors(db: Session, org_id: uuid.UUID, payload: dict[str, Any]) -> None:
    """Tell each of this buying company's vendors about its own expiring certificates.

    Runs in the buying company's context. Nothing in `payload` is read: what to do is
    decided here and by the Vendors module, never by the envelope.
    """
    if not vendor_directory_available():
        # Vendors is not installed in this deployment. There is nothing to scan, and a
        # vendor is never guessed at.
        return
    if not rules.effective(db, org_id)["auto_scan"]:
        return  # this company switched automatic reminders off
    vendors = vendor_directory(db, org_id) or []
    reached = 0
    visited = 0
    for vendor_org_id in dict.fromkeys(vendors):
        set_tenant_context(db, org_id=vendor_org_id, org_kind=OrgKind.VENDOR, user_id=None)
        try:
            reached += _remind_one_vendor(db, vendor_org_id)
            visited += 1
        finally:
            # Always back to the company the job belongs to, success or not.
            set_tenant_context(db, org_id=org_id, org_kind=OrgKind.BUYER, user_id=None)
    if reached:
        record(
            db,
            org_id=org_id,
            action="notifications.vendor_expiry_reminded",
            subject_type="job",
            subject_id=JOB,
            data={"vendors_scanned": visited, "people_alerted": reached},
        )


each_company(JOB, WHEN)
