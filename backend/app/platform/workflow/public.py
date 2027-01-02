"""Public interface of the approval engine (every module may use it).

    start(db, actor, *, ladder, owner_module, subject_type, subject_id, amount_paise,
          project_id=None, title=None)              -> request view
    resubmit(db, actor, request_id, *, comment=None, amount_paise=None)
    withdraw(db, actor, request_id, *, reason=None)
    set_hold(db, actor, request_id, *, owner_module, reason)   # blocks approval
    release_hold(db, actor, request_id, *, owner_module)
    for_subject(db, *, owner_module, subject_type, subject_id) -> latest request or None
    approvals_summary(db, actor) -> open approvals counted and valued (by state, by ladder,
                                    on hold), scoped as the inbox is, plus "waiting for me"
    waiting_list(db, actor)      -> the same ones, each with its record, amount and project;
                                    for the Super Admin every open one
    waiting_for(db, actor)       -> {"count", "value_paise", "oldest_at"} for one person
    signatures(db, request_id)   -> who approved each step, for a printed document
    bulk_limit(db, org_id)       -> value above which a bulk order needs approval (paise)

Ladders: "requisition", "order", "payment". Amounts in paise. The owning module listens to
`workflow.approval_decided.v1` (outcome: approved, rejected, clarification_requested,
withdrawn) to update its own record; it never reads the engine's tables.
"""

from __future__ import annotations

from app.platform.workflow.alerts import rupees
from app.platform.workflow.rules import LADDERS, bulk_limit
from app.platform.workflow.service import (
    InvalidRequest,
    approvals_summary,
    for_subject,
    release_hold,
    resubmit,
    set_hold,
    signatures,
    start,
    waiting_for,
    waiting_list,
    withdraw,
)

__all__ = [
    "LADDERS",
    "InvalidRequest",
    "approvals_summary",
    "bulk_limit",
    "for_subject",
    "release_hold",
    "resubmit",
    "rupees",
    "set_hold",
    "signatures",
    "start",
    "waiting_for",
    "waiting_list",
    "withdraw",
]
