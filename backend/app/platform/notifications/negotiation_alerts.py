"""Instant alerts for the Negotiation events (Notification Center, 25 Dec 2026).

Negotiation publishes `negotiation.round_started`, `negotiation.round_closing_soon` (its
timed job, once per round, for the invited vendors that have not bid yet) and
`negotiation.shortlist_proposed`;
the relay delivers both in the **buying company's** context. This module turns them into
in-app alerts. It reads none of Negotiation's tables and never imports it.

Two different kinds of recipient:

* **round started** — the vendors invited to that round. Each vendor is its own company,
  so the alert is written in the vendor's own context, to its active users, and the
  buyer's context is put back afterwards (the same path `vendor_portal` uses for an RFQ).
  Only what the vendor already knows goes into it: the RFQ number, the round number, the
  kind of round and the deadline. **No rate, no internal target, and nothing about any
  other vendor.**
* **shortlist proposed** — the buying company's own Engineering Head and Procurement
  Manager, and only while the shortlist is `awaiting_approval`.

**Why there is a port.** The alert must reach only a vendor that really was invited, and
the payload is the publisher's data, not proof. The proof is Negotiation's own
vendor-context read, but `notifications` is a platform module and `negotiation` is
optional, so neither may import the other (ADR-0013, boundary rule 2). The composition
root joins them instead: `wire_negotiation_alerts` in `app/main.py` registers Negotiation's
reader here. With no reader registered nothing is verified, so **nothing is sent** — the
alert is never guessed from the payload alone.

Every alert carries a dedupe key, so a retried delivery never alerts anybody twice, and
all of it happens in the transaction the relay shares with the delivery record.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import set_tenant_context
from app.core.principal import OrgKind
from app.platform.access.public import role_holders
from app.platform.identity.public import tenant_users
from app.platform.notifications.ports import vendor_round_reader_available, vendor_rounds
from app.platform.notifications.public import notify_many
from app.platform.relay.public import Event, on

MODULE = "notifications"
# Re-checked against the company at delivery time by the relay. A plain string, not an
# import: a platform module may not import an optional one.
CAPABILITY = "negotiation.core"
# The two designations the founder's rules put on a shortlist (negotiation specification:
# "Approve shortlist - Engineering" and "- Procurement").
APPROVER_ROLES = ("engineering_head", "procurement_manager")


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _deadline(value: Any) -> str:
    """The deadline as the vendor should read it, or '' if the payload has none."""
    try:
        when = dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return ""
    return when.strftime("%d %b %Y, %H:%M")


def _active_user_ids(db: Session) -> list[uuid.UUID]:
    """The active users of the company in the current tenant context.

    Anything that is not a real user id is dropped rather than passed on: a recipient is
    only ever somebody the identity module actually returned.
    """
    out = []
    for row in tenant_users(db):
        if row.get("status") != "active":
            continue
        user_id = _uuid(row.get("user_id"))
        if user_id is not None:
            out.append(user_id)
    return out


def _invited_round(db: Session, round_id: uuid.UUID, buyer: uuid.UUID) -> dict[str, Any] | None:
    """The round as this vendor sees it, or None if it was not invited to it.

    Runs in the vendor's own tenant context, so Negotiation's own row-level security
    decides what comes back; a vendor that was not invited simply has no such row.
    """
    rows = vendor_rounds(db)
    if rows is None:
        return None
    for row in rows:
        if _uuid(row.get("round_id")) == round_id and _uuid(row.get("company_org_id")) == buyer:
            return row
    return None


@on("negotiation.round_started", version=1, consumer=MODULE, capability=CAPABILITY)
def round_started(db: Session, event: Event) -> None:
    """Tell each invited vendor's team that a revised rate is asked for."""
    payload = event.payload
    round_id = _uuid(payload.get("round_id"))
    vendors = payload.get("vendor_org_ids")
    if round_id is None or not isinstance(vendors, list):
        return
    if not vendor_round_reader_available():
        # Negotiation is not installed in this deployment, so nothing can be verified and
        # nothing is sent. Never alert a vendor on the payload's word alone. (Asking the
        # reader itself here would be wrong twice over: it answers only in a vendor's own
        # context, and this runs in the buying company's.)
        return

    rfq_number = str(payload.get("rfq_number") or "").strip()
    round_no = payload.get("round_no")
    kind = str(payload.get("kind") or "").strip()
    deadline = _deadline(payload.get("deadline_at"))
    buyer = event.org_id

    for vendor in filter(None, map(_uuid, vendors)):
        set_tenant_context(db, org_id=vendor, org_kind=OrgKind.VENDOR, user_id=None)
        try:
            row = _invited_round(db, round_id, buyer)
            if row is None:
                continue  # not invited to this round, or no longer able to see it
            users = _active_user_ids(db)
            if not users:
                continue  # nobody active to tell; never invent a recipient
            company = row.get("company_name") or "the buying company"
            number = rfq_number or str(row.get("rfq_number") or "")
            no = round_no if isinstance(round_no, int) else row.get("round_no")
            body = (
                f"{company} has started round {no}"
                f"{f' ({kind})' if kind else ''} on RFQ {number}"
                " and is asking for your revised rate."
            )
            if deadline:
                body += f" Submit it by {deadline}."
            notify_many(
                db,
                org_id=vendor,
                recipient_user_ids=users,
                source_module=MODULE,
                event_type="negotiation_round_started",
                kind="action",
                title=f"Revised rate asked for on RFQ {number} (round {no})",
                body=body,
                subject_type="negotiation_round",
                subject_id=str(round_id),
                link_path="/negotiations/me/requests",
                # Stable for this round and this vendor: a replayed event changes nothing.
                dedupe_key=f"negotiation_round_started:{round_id}",
            )
        finally:
            set_tenant_context(db, org_id=buyer, org_kind=OrgKind.BUYER, user_id=None)


@on("negotiation.round_closing_soon", version=1, consumer=MODULE, capability=CAPABILITY)
def round_closing_soon(db: Session, event: Event) -> None:
    """Remind each invited vendor that has not bid yet that the round closes soon. Sent
    by Negotiation's timed job, once per round. As with a round started, the round is
    checked in the vendor's own context first, and a round no longer open for the vendor
    (closed, or the company stopped taking its bids) reminds nobody."""
    payload = event.payload
    round_id = _uuid(payload.get("round_id"))
    vendors = payload.get("vendor_org_ids")
    if round_id is None or not isinstance(vendors, list):
        return
    if not vendor_round_reader_available():
        return  # nothing can be verified, so nothing is sent
    deadline = _deadline(payload.get("deadline_at"))
    buyer = event.org_id
    for vendor in filter(None, map(_uuid, vendors)):
        set_tenant_context(db, org_id=vendor, org_kind=OrgKind.VENDOR, user_id=None)
        try:
            row = _invited_round(db, round_id, buyer)
            if row is None or not row.get("open"):
                continue
            users = _active_user_ids(db)
            if not users:
                continue
            company = row.get("company_name") or "the buying company"
            number = str(row.get("rfq_number") or payload.get("rfq_number") or "")
            no = row.get("round_no")
            body = f"Round {no} of {company} on RFQ {number} closes soon"
            body += f", at {deadline}." if deadline else "."
            body += " You have not sent a revised rate in this round yet."
            notify_many(
                db,
                org_id=vendor,
                recipient_user_ids=users,
                source_module=MODULE,
                event_type="negotiation_round_closing_soon",
                kind="action",
                title=f"Round {no} on RFQ {number} closes soon",
                body=body,
                subject_type="negotiation_round",
                subject_id=str(round_id),
                link_path="/negotiations/me/requests",
                dedupe_key=f"negotiation_round_closing_soon:{round_id}",
            )
        finally:
            set_tenant_context(db, org_id=buyer, org_kind=OrgKind.BUYER, user_id=None)


@on("negotiation.shortlist_proposed", version=1, consumer=MODULE, capability=CAPABILITY)
def shortlist_proposed(db: Session, event: Event) -> None:
    """Tell the two approvers that a shortlist is waiting for them."""
    payload = event.payload
    if payload.get("awaiting_approval") is not True:
        return  # the Simple preset approves nothing, so there is nobody to tell
    negotiation_id = _uuid(payload.get("negotiation_id"))
    if negotiation_id is None:
        return

    rfq_number = str(payload.get("rfq_number") or "").strip()
    vendors = payload.get("vendors")
    # Role holders of this company only; the relay already put us in its context.
    people: list[uuid.UUID] = []
    for role in APPROVER_ROLES:
        people.extend(role_holders(db, role))
    active = set(_active_user_ids(db))
    recipients = [p for p in dict.fromkeys(people) if p in active]
    if not recipients:
        return  # nobody holds those roles, or none of them is active

    shortlisted = (
        f"{vendors} shortlisted vendor{'s' if vendors != 1 else ''}"
        if isinstance(vendors, int)
        else "The shortlist"
    )
    notify_many(
        db,
        org_id=event.org_id,
        recipient_user_ids=recipients,
        source_module=MODULE,
        event_type="negotiation_shortlist_proposed",
        kind="action",
        title=f"Negotiation shortlist awaiting approval - RFQ {rfq_number}",
        body=(
            f"{shortlisted} on RFQ {rfq_number} has been proposed for negotiation and is"
            " waiting for the Engineering and Procurement approvals before any round can"
            " start."
        ),
        subject_type="negotiation",
        subject_id=str(negotiation_id),
        link_path=f"/negotiations/{negotiation_id}",
        dedupe_key=f"negotiation_shortlist_proposed:{negotiation_id}",
    )
