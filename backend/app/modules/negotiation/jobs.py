"""Negotiation's timed job: rounds close on time, and vendors are reminded before they do.

Every five minutes, for every buying company that has the Negotiation licence (the
scheduler, `docs/implementation/scheduler.md`):

1. **A round past its deadline is closed and written to the audit trail then**, not only
   when somebody next opens the screen. It is stamped closed at its deadline, as before
   (`service._settle_expired`), so nothing about the result changes; only the trail is on
   time.
2. **A round closing soon is reminded once.** When less than two hours are left - or a
   quarter of the round's time, if that is shorter (15 minutes in a one-hour round) - the
   invited vendors that have not bid in the round yet are sent
   `negotiation.round_closing_soon`. The Notification Center turns it into an alert in each
   vendor's own inbox (`notifications/negotiation_alerts.py`). The round remembers it was
   reminded (`reminded_at`), so a vendor is reminded once, however often this runs. No
   rate, no rank and no internal target is in the event.

Nothing here is read from a payload: the job only looks at the company's own rounds.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.events import publish
from app.modules.negotiation.service import CAPABILITY, MODULE, _settle_expired
from app.platform.audit.public import record
from app.platform.jobs.public import Every, each_company, job

JOB = "negotiation.rounds_on_time"
WHEN = Every(minutes=5)
REMIND_HOURS = 2  # at most this long before the deadline
REMIND_SHARE = 4  # ... and in a short round, in its last quarter


def _expire(db: Session) -> int:
    """Close the company's rounds whose deadline has passed. Returns how many."""
    ids = list(
        db.scalars(
            text(
                "SELECT DISTINCT negotiation_id FROM negotiation_rounds"
                " WHERE closed_at IS NULL AND deadline_at <= now()"
            )
        )
    )
    return _settle_expired(db, ids)


def _remind(db: Session, org_id: uuid.UUID) -> int:
    """Remind the vendors of rounds closing soon that have not bid yet. Returns how many
    rounds were reminded."""
    due = db.execute(
        text(
            "UPDATE negotiation_rounds r SET reminded_at = now()"
            " FROM negotiations n"
            " WHERE n.id = r.negotiation_id AND n.status = 'open'"
            " AND r.closed_at IS NULL AND r.reminded_at IS NULL AND r.deadline_at > now()"
            " AND r.deadline_at - now() <= least(make_interval(hours => :h),"
            "     (r.deadline_at - r.started_at) / :share)"
            " RETURNING r.id, r.negotiation_id, r.round_no, r.kind, r.deadline_at, r.invited,"
            " n.rfq_id, n.rfq_number"
        ),
        {"h": REMIND_HOURS, "share": REMIND_SHARE},
    ).all()
    reminded = 0
    for r in due:
        bid = set(
            db.scalars(
                text("SELECT DISTINCT vendor_org_id FROM negotiation_bids WHERE round_id = :r"),
                {"r": r.id},
            )
        )
        waiting = [v for v in r.invited if v not in bid]
        if not waiting:
            continue  # every invited vendor has bid: nobody to remind
        publish(
            db,
            org_id=org_id,
            module=MODULE,
            event_type="negotiation.round_closing_soon",
            version=1,
            payload={
                "negotiation_id": str(r.negotiation_id),
                "round_id": str(r.id),
                "rfq_id": str(r.rfq_id),
                "rfq_number": r.rfq_number,
                "round_no": r.round_no,
                "kind": r.kind,
                "deadline_at": r.deadline_at.isoformat(),
                "vendor_org_ids": [str(v) for v in waiting],
            },
        )
        record(
            db,
            org_id=org_id,
            action="negotiation.round_reminded",
            subject_type="negotiation",
            subject_id=str(r.negotiation_id),
            data={"round": r.round_no, "vendors": len(waiting)},
        )
        reminded += 1
    return reminded


@job(JOB, capability=CAPABILITY)
def rounds_on_time(db: Session, org_id: uuid.UUID, payload: dict[str, Any]) -> None:
    """Runs in the buying company's own context, only where it has the licence. Nothing
    in `payload` is read."""
    _expire(db)
    _remind(db, org_id)


each_company(JOB, WHEN)
