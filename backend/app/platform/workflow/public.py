"""Public interface of the approval engine (every module may use it).

    start(db, actor, *, ladder, owner_module, subject_type, subject_id, amount_paise,
          project_id=None, title=None)              -> request view
    resubmit(db, actor, request_id, *, comment=None, amount_paise=None)
    withdraw(db, actor, request_id, *, reason=None)
    set_hold(db, actor, request_id, *, owner_module, reason)   # blocks approval
    release_hold(db, actor, request_id, *, owner_module)
    for_subject(db, *, owner_module, subject_type, subject_id) -> latest request or None

Ladders: "requisition", "order", "payment". Amounts in paise. The owning module listens to
`workflow.approval_decided.v1` (outcome: approved, rejected, clarification_requested,
withdrawn) to update its own record; it never reads the engine's tables.
"""

from __future__ import annotations

from app.platform.workflow.rules import LADDERS
from app.platform.workflow.service import (
    InvalidRequest,
    for_subject,
    release_hold,
    resubmit,
    set_hold,
    start,
    withdraw,
)

__all__ = [
    "LADDERS",
    "InvalidRequest",
    "for_subject",
    "release_hold",
    "resubmit",
    "set_hold",
    "start",
    "withdraw",
]
