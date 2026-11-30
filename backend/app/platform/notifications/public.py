"""Public interface of the Notification Center. Every module may use it.

    notify(db, *, org_id, recipient_user_id, source_module, event_type, title,
           body="", kind="info", subject_type=None, subject_id=None,
           link_path=None, dedupe_key=None)            -> notification id or None
    notify_many(db, *, recipient_user_ids, ...)        -> list of ids that were created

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

from app.platform.notifications.service import KINDS, InvalidNotification, create

__all__ = ["KINDS", "InvalidNotification", "notify", "notify_many"]

notify = create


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
