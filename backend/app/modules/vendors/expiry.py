"""Vendor certificates about to expire (founder decision V10, 10 Dec 2026).

A vendor document with an expiry date (GST certificate, PAN card, ISO and other
certificates) is flagged one month (30 days) before it expires, at two levels:

1. the vendor's own team - in the Vendor Portal (`GET /vendors/me/expiring-documents`)
   and, once the Notification Center offers the event, as a reminder to its users;
2. the company's chosen managers - `GET /vendors/expiring-documents` for the company,
   and the reminder to the roles and people the company picks
   (`GET / PUT /vendors/alert-settings`; default: the Procurement Manager, who checks
   vendors, V6).

The reminder is offered to the Notification Center as the event `vendor_doc_expiry`.
The Notification Center (Savitri) still has to list that event; until then the source
is simply not registered and nothing is sent, while both lists work.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal
from app.platform.access.public import buyer_role_codes
from app.platform.audit.public import record
from app.platform.identity.public import user_status
from app.platform.notifications.public import (
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
)

MODULE = "vendors"
EVENT = "vendor_doc_expiry"
IST = ZoneInfo("Asia/Kolkata")
ALERT_DAYS = 30  # "a month before" (V10)
DEFAULT_ROLES = ("procurement_manager",)
VENDOR_TEAM_ROLES = ("vendor_admin", "vendor")
DOC_NAMES = {
    "gst_certificate": "GST certificate",
    "pan_card": "PAN card",
    "cancelled_cheque": "Cancelled cheque",
    "certificate": "Certificate",
    "other": "Document",
}

_COLUMNS = "d.id, d.org_id AS vendor_org_id, d.doc_type, d.title, d.valid_until, d.filename"


def _today() -> dt.date:
    """The Indian day, as the Notification Center counts it."""
    return dt.datetime.now(IST).date()


def _name(row: Any) -> str:
    base = DOC_NAMES.get(row["doc_type"], "Document")
    return f"{base}: {row['title']}" if row.get("title") else base


def _shape(row: Any, today: dt.date) -> dict[str, Any]:
    out = dict(row)
    left = (row["valid_until"] - today).days
    out["days_left"] = left
    out["expired"] = left < 0
    out["name"] = _name(row)
    return out


# -- lists ------------------------------------------------------------------------------


def own_expiring(db: Session, principal: Principal) -> list[dict[str, Any]]:
    """The vendor's own current documents that expire within a month (or already have)."""
    return own_expiring_for(db, principal.org_id, _today())


def company_expiring(db: Session, days: int = ALERT_DAYS) -> list[dict[str, Any]]:
    """Documents of the vendors this company works with (checking, approved or
    suspended) that expire within `days` (or already have), with the vendor's name."""
    today = _today()
    rows = db.execute(
        text(
            f"SELECT {_COLUMNS}, r.id AS relationship_id, r.status AS relationship_status,"  # noqa: S608
            " p.display_name AS vendor_name"
            " FROM buyer_vendor_relationships r"
            " JOIN vendor_documents d ON d.org_id = r.vendor_org_id"
            " LEFT JOIN vendor_profiles p ON p.org_id = r.vendor_org_id"
            " WHERE r.org_id = app_current_org()"
            " AND r.status IN ('pending_check', 'pending_approval', 'info_requested',"
            "   'approved', 'suspended')"
            " AND d.status = 'current' AND d.valid_until IS NOT NULL"
            " AND d.valid_until <= :limit"
            " ORDER BY d.valid_until, p.display_name"
        ),
        {"limit": today + dt.timedelta(days=days)},
    ).mappings()
    return [_shape(r, today) for r in rows]


# -- the company's choice of who is alerted -------------------------------------------------


def settings(db: Session) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT expiry_alert_roles, expiry_alert_users, updated_by, updated_at"
            " FROM vendor_alert_settings WHERE org_id = app_current_org()"
        )
    ).first()
    if row is None:
        return {
            "alert_days": ALERT_DAYS,
            "roles": list(DEFAULT_ROLES),
            "users": [],
            "updated_by": None,
            "updated_at": None,
        }
    return {
        "alert_days": ALERT_DAYS,
        "roles": list(row.expiry_alert_roles),
        "users": [str(u) for u in row.expiry_alert_users],
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


def set_settings(
    db: Session, actor: Principal, *, roles: Sequence[str], users: Sequence[uuid.UUID]
) -> dict[str, Any]:
    roles = sorted(set(roles))
    users = sorted(set(users), key=str)
    if not roles and not users:
        raise Conflict("choose at least one role or person to alert")
    unknown = sorted(set(roles) - buyer_role_codes(db))
    if unknown:
        raise Conflict(f"unknown role: {', '.join(unknown)}")
    for u in users:
        if user_status(db, u) != "active":
            raise Conflict("every person alerted must be an active user of this company")
    before = settings(db)
    db.execute(
        text(
            "INSERT INTO vendor_alert_settings (org_id, expiry_alert_roles,"
            " expiry_alert_users, updated_by) VALUES (app_current_org(), :r, :u, :by)"
            " ON CONFLICT (org_id) DO UPDATE SET expiry_alert_roles = :r,"
            " expiry_alert_users = :u, updated_by = :by, updated_at = now()"
        ),
        {"r": roles, "u": users, "by": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="vendors.expiry_alerts_set",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_alert_settings",
        subject_id=str(actor.org_id),
        data={
            "before": {"roles": before["roles"], "users": before["users"]},
            "after": {"roles": roles, "users": [str(u) for u in users]},
        },
    )
    return settings(db)


# -- reminders (Notification Center "Upcoming events") ---------------------------------------


def _event(
    row: dict[str, Any], key: str, message: str, who: tuple[Recipient, ...]
) -> ReminderEvent:
    left = row["days_left"]
    title = (
        f"{row['name']} expired"
        if left < 0
        else f"{row['name']} expires in {left} day{'s' if left != 1 else ''}"
    )
    return ReminderEvent(
        kind=EVENT,
        key=key,
        title=title,
        message=message,
        recipients=who,
        priority="high" if left <= 7 else "medium",
        due_date=row["valid_until"],
        reference=str(row["id"]),
        channels=("inapp", "email"),
    )


def _reminders(db: Session, ctx: ScanContext) -> Sequence[ReminderEvent]:
    """Run for each company scan: a vendor company gets its own expiring documents for its
    team; a buyer company gets its vendors' expiring documents for its chosen managers.
    Once a week until 7 days before, then daily (the key carries the date)."""
    out: list[ReminderEvent] = []
    kind = db.scalar(text("SELECT current_setting('app.org_kind', true)"))
    today = ctx.today

    def due_today(left: int) -> bool:
        return left <= 7 or left % 7 == 2 or left == ALERT_DAYS

    if kind == "vendor":
        team = tuple(Recipient("role", r) for r in VENDOR_TEAM_ROLES)
        for row in own_expiring_for(db, ctx.org_id, today):
            if due_today(row["days_left"]):
                out.append(
                    _event(
                        row,
                        f"vendor_doc:{row['id']}:{today.isoformat()}",
                        "Upload the renewed document in the Vendor Portal so your buyers "
                        "keep you approved.",
                        team,
                    )
                )
        return out
    chosen = settings(db)
    who = tuple(Recipient("role", r) for r in chosen["roles"]) + tuple(
        Recipient("user", u) for u in chosen["users"]
    )
    for row in company_expiring(db):
        if due_today(row["days_left"]):
            out.append(
                _event(
                    row,
                    f"vendor_doc:{row['relationship_id']}:{row['id']}:{today.isoformat()}",
                    f"Vendor {row['vendor_name'] or ''}: ask for the renewed document.".replace(
                        "Vendor : ", "Vendor: "
                    ),
                    who,
                )
            )
    return out


def own_expiring_for(db: Session, vendor_org_id: uuid.UUID, today: dt.date) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {_COLUMNS} FROM vendor_documents d"  # noqa: S608
            " WHERE d.org_id = :o AND d.status = 'current' AND d.valid_until IS NOT NULL"
            " AND d.valid_until <= :limit ORDER BY d.valid_until"
        ),
        {"o": vendor_org_id, "limit": today + dt.timedelta(days=ALERT_DAYS)},
    ).mappings()
    return [_shape(r, today) for r in rows]


def register() -> bool:
    """Offer the reminders once the Notification Center lists the event; returns whether
    it did."""
    try:
        register_source(MODULE, (EVENT,), _reminders)
    except ValueError:
        return False
    return True


REGISTERED = register()
