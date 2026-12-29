"""Reminder rules of one company — the Notification Center's Rules tab.

What a company decides: which of the eleven reminder events it watches, which channels may
be used, how many days ahead a reminder should start, and whether it wants automatic
scanning.

A company that has never saved anything has no row and gets `DEFAULTS`, which are the
reference values of the front-end prototype (`frontend/prototype/`, `settings.remind`).

**Phase 2 stores the settings only.** Nothing scans bills, RFQs, deliveries or approvals,
and nothing is sent by e-mail, SMS or WhatsApp. `auto_scan` has one effect today: switched
off, it stops the daily certificate-expiry reminder to the company's vendors
(`vendor_expiry_job`). The company's own reminders are still sent by a person.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.audit.public import record

# The ten reminder events of the prototype's Rules tab, in the order it shows them, and
# then the ones the founder added afterwards, in the order they were decided. A new event
# goes at the end so the order of the ones a company has already answered for never moves.
EVENTS: dict[str, str] = {
    "bill_overdue": "Overdue bill payment",
    "bill_due": "Bill due soon",
    "rfq_deadline": "RFQ quotation deadline",
    "delivery": "Delivery due",
    "approval": "Approval pending",
    "po_ack": "PO acknowledgement pending",
    "bulk_expiry": "Bulk order validity",
    "invoice_issue": "Invoice mismatch",
    "gst_risk": "GST filing / ITC risk",
    "low_stock": "Low stock",
    # Founder decision V10 (10 Dec 2026), supplied by the Vendors module: a vendor's
    # certificate (GST certificate, PAN card, ISO and others) 30 days before it expires.
    "vendor_doc_expiry": "Vendor certificate expiry",
}

# Channels a company may switch on. Only "inapp" delivers anything in Phase 1 and 2; the
# other three are stored as a preference and send nothing yet.
CHANNELS: dict[str, str] = {
    "inapp": "In-app notification",
    "email": "E-mail",
    "sms": "SMS",
    "whatsapp": "WhatsApp",
}
DELIVERS_TODAY = ("inapp",)

# Lead times in days: how early a reminder should start.
LEADS: dict[str, str] = {
    "bill": "Bill due",
    "delivery": "Delivery",
    "rfq": "RFQ deadline",
    "approval": "Approval age",
}
MAX_LEAD_DAYS = 90

# Reference defaults, taken from the prototype.
DEFAULT_CHANNELS = {"inapp": True, "email": True, "sms": True, "whatsapp": False}
DEFAULT_LEAD_DAYS = {"bill": 5, "delivery": 3, "rfq": 2, "approval": 2}
DEFAULT_AUTO_SCAN = True

COLUMNS = (
    "channel_inapp, channel_email, channel_sms, channel_whatsapp, bill_lead_days,"
    " delivery_lead_days, rfq_lead_days, approval_lead_days, auto_scan, updated_at, updated_by"
)


class InvalidRules(ValueError):
    """The company asked for a setting that cannot be stored."""


def defaults() -> dict[str, Any]:
    return {
        "source": "defaults",
        "events": dict.fromkeys(EVENTS, True),
        "channels": dict(DEFAULT_CHANNELS),
        "lead_days": dict(DEFAULT_LEAD_DAYS),
        "auto_scan": DEFAULT_AUTO_SCAN,
        "updated_at": None,
        "updated_by": None,
    }


def effective(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    """The rules in force for this company: its saved row, else the reference defaults."""
    row = db.execute(
        text(f"SELECT {COLUMNS} FROM notification_rules WHERE org_id = :o"),  # noqa: S608
        {"o": org_id},
    ).first()
    if row is None:
        return defaults()
    saved = {
        r.event_type: r.enabled
        for r in db.execute(
            text("SELECT event_type, enabled FROM notification_rule_events WHERE org_id = :o"),
            {"o": org_id},
        )
    }
    return {
        "source": "company",
        # An event the company has never answered for stays on, as in the prototype.
        "events": {e: bool(saved.get(e, True)) for e in EVENTS},
        "channels": {
            "inapp": row.channel_inapp,
            "email": row.channel_email,
            "sms": row.channel_sms,
            "whatsapp": row.channel_whatsapp,
        },
        "lead_days": {
            "bill": row.bill_lead_days,
            "delivery": row.delivery_lead_days,
            "rfq": row.rfq_lead_days,
            "approval": row.approval_lead_days,
        },
        "auto_scan": row.auto_scan,
        "updated_at": row.updated_at,
        "updated_by": str(row.updated_by) if row.updated_by else None,
    }


def options() -> dict[str, Any]:
    """What the Rules tab may offer, with labels and what actually delivers today."""
    return {
        "events": [{"id": k, "label": v} for k, v in EVENTS.items()],
        "channels": [
            {"id": k, "label": v, "delivers": k in DELIVERS_TODAY} for k, v in CHANNELS.items()
        ],
        "lead_days": [{"id": k, "label": v} for k, v in LEADS.items()],
        "max_lead_days": MAX_LEAD_DAYS,
        "automatic_reminders_run": False,  # the company's own reminders: a person sends them
    }


# -- saving ----------------------------------------------------------------------------


def _merge_flags(
    name: str, known: dict[str, str], current: dict[str, bool], asked: dict[str, bool] | None
) -> dict[str, bool]:
    if asked is None:
        return current
    unknown = sorted(set(asked) - set(known))
    if unknown:
        raise InvalidRules(f"unknown {name}: {', '.join(unknown)}")
    for key, value in asked.items():
        if not isinstance(value, bool):
            raise InvalidRules(f"{name} {key} must be true or false")
    return {**current, **asked}


def _merge_lead_days(current: dict[str, int], asked: dict[str, int] | None) -> dict[str, int]:
    if asked is None:
        return current
    unknown = sorted(set(asked) - set(LEADS))
    if unknown:
        raise InvalidRules(f"unknown lead time: {', '.join(unknown)}")
    for key, value in asked.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidRules(f"lead time {key} must be a whole number of days")
        if not 0 <= value <= MAX_LEAD_DAYS:
            raise InvalidRules(f"lead time {key} must be between 0 and {MAX_LEAD_DAYS} days")
    return {**current, **asked}


def save(
    db: Session,
    actor: Principal,
    *,
    events: dict[str, bool] | None = None,
    channels: dict[str, bool] | None = None,
    lead_days: dict[str, int] | None = None,
    auto_scan: bool | None = None,
) -> dict[str, Any]:
    """Change the company's rules. Only the parts that are given change; the rest stay.

    The caller must hold `notifications.setup` (checked in `api.py`).
    """
    before = effective(db, actor.org_id)
    new_events = _merge_flags("event", EVENTS, before["events"], events)
    new_channels = _merge_flags("channel", CHANNELS, before["channels"], channels)
    new_leads = _merge_lead_days(before["lead_days"], lead_days)
    new_auto = before["auto_scan"] if auto_scan is None else auto_scan
    if not isinstance(new_auto, bool):
        raise InvalidRules("auto_scan must be true or false")
    if not any(new_channels.values()):
        raise InvalidRules("at least one channel must stay switched on")

    db.execute(
        text(
            "INSERT INTO notification_rules (org_id, channel_inapp, channel_email, channel_sms,"
            " channel_whatsapp, bill_lead_days, delivery_lead_days, rfq_lead_days,"
            " approval_lead_days, auto_scan, updated_by)"
            " VALUES (:o, :inapp, :email, :sms, :whatsapp, :bill, :delivery, :rfq, :approval,"
            " :auto, :by) ON CONFLICT (org_id) DO UPDATE SET channel_inapp = :inapp,"
            " channel_email = :email, channel_sms = :sms, channel_whatsapp = :whatsapp,"
            " bill_lead_days = :bill, delivery_lead_days = :delivery, rfq_lead_days = :rfq,"
            " approval_lead_days = :approval, auto_scan = :auto, updated_by = :by,"
            " updated_at = now()"
        ),
        {
            "o": actor.org_id,
            "inapp": new_channels["inapp"],
            "email": new_channels["email"],
            "sms": new_channels["sms"],
            "whatsapp": new_channels["whatsapp"],
            "bill": new_leads["bill"],
            "delivery": new_leads["delivery"],
            "rfq": new_leads["rfq"],
            "approval": new_leads["approval"],
            "auto": new_auto,
            "by": actor.user_id,
        },
    )
    for event_type, enabled in new_events.items():
        db.execute(
            text(
                "INSERT INTO notification_rule_events (org_id, event_type, enabled)"
                " VALUES (:o, :e, :on) ON CONFLICT (org_id, event_type)"
                " DO UPDATE SET enabled = :on"
            ),
            {"o": actor.org_id, "e": event_type, "on": enabled},
        )

    after = effective(db, actor.org_id)
    changed = {
        part: {"before": before[part], "after": after[part]}
        for part in ("events", "channels", "lead_days", "auto_scan")
        if before[part] != after[part]
    }
    record(
        db,
        org_id=actor.org_id,
        action="notifications.rules_changed",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="notification_rules",
        subject_id=str(actor.org_id),
        data={"changed": changed, "first_time": before["source"] == "defaults"},
    )
    return after
