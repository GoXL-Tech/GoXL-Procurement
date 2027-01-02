"""Public interface of the Notification Center. Every module may use it.

    notify(db, *, org_id, recipient_user_id, source_module, event_type, title,
           body="", kind="info", subject_type=None, subject_id=None,
           link_path=None, dedupe_key=None)            -> notification id or None
    notify_many(db, *, recipient_user_ids, ...)        -> list of ids that were created
    inbox(db, principal, unread_only=..., limit=...)   -> the signed-in person's own alerts
    reminder_rules(db, org_id)                         -> the company's reminder rules

For the Upcoming Events tab, an owning module registers an event source once, at import
time, and the Notification Center asks it whenever somebody opens the screen:

    register_source("payables", ("bill_due", "bill_overdue"), my_source)

    def my_source(db, ctx) -> Sequence[ReminderEvent]: ...

`ctx` carries the company, today's date, the company's lead times and the event types it
still watches. The source only looks at its **own** tables; the Notification Center applies
the company's rules, sorts the events, sends them and keeps the delivery log.

This is the **only** way an alert is created: there is no endpoint a browser can call. The
write happens in the caller's own transaction, so an alert appears only if the business
change that caused it was also saved.

Rules the Notification Center enforces for the caller:

* `org_id` must be the company of the transaction already in progress;
* the person must be a user of that company;
* `source_module` must be an installed module (the sender names itself);
* `dedupe_key`, when given, makes the call safe to repeat: the second call stores nothing
  and returns None, so a retried job does not alert the same person twice.

`kind` is "info", "action" (the person has to do something) or "alert" (something is
wrong). `link_path` is the screen path the front end should open.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy.orm import Session

from app.platform.notifications.events import (
    PRIORITIES,
    Recipient,
    ReminderEvent,
    ScanContext,
    register_source,
    unregister_source,
)
from app.platform.notifications.ports import (
    register_finished_reader,
    register_vendor_directory,
    register_vendor_round_reader,
    unregister_vendor_directory,
    unregister_vendor_round_reader,
    vendor_directory_available,
    vendor_round_reader_available,
)
from app.platform.notifications.rules import (
    CHANNELS,
    EVENTS,
    InvalidRules,
    effective,
)
from app.platform.notifications.service import KINDS, InvalidNotification, create, inbox

__all__ = [
    "CHANNELS",
    "EVENTS",
    "KINDS",
    "PRIORITIES",
    "InvalidNotification",
    "InvalidRules",
    "Recipient",
    "ReminderEvent",
    "ScanContext",
    "inbox",
    "notify",
    "notify_many",
    "register_finished_reader",
    "register_source",
    "register_vendor_directory",
    "register_vendor_round_reader",
    "reminder_rules",
    "unregister_source",
    "unregister_vendor_directory",
    "unregister_vendor_round_reader",
    "vendor_directory_available",
    "vendor_round_reader_available",
]

notify = create

# What the company watches, on which channels and how many days ahead. A later phase's
# scanner reads this; in Phase 2 nothing acts on it.
reminder_rules = effective


def notify_many(
    db: Session,
    *,
    org_id: uuid.UUID,
    recipient_user_ids: Iterable[uuid.UUID],
    source_module: str,
    event_type: str,
    title: str,
    body: str = "",
    kind: str = "info",
    subject_type: str | None = None,
    subject_id: str | None = None,
    link_path: str | None = None,
    dedupe_key: str | None = None,
) -> list[uuid.UUID]:
    """The same alert for several people (an approver group, a department). Each person
    gets their own private row; duplicates are skipped."""
    created: list[uuid.UUID] = []
    for user_id in dict.fromkeys(recipient_user_ids):
        new_id = create(
            db,
            org_id=org_id,
            recipient_user_id=user_id,
            source_module=source_module,
            event_type=event_type,
            title=title,
            body=body,
            kind=kind,
            subject_type=subject_type,
            subject_id=subject_id,
            link_path=link_path,
            dedupe_key=dedupe_key,
        )
        if new_id is not None:
            created.append(new_id)
    return created
