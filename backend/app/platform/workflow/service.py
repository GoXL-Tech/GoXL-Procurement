"""Approval requests: start, approve / reject / clarify, resubmit, withdraw, holds, reads.

Flow (journey PDF screens 4, 12, 17; approval-matrix.md section 6):
1. The owning module starts a request for one of its records (ladder, amount, project).
2. The rule (project's own, else company's) and the amount band give the chain of roles.
   Steps for roles the raiser holds are skipped. The chain is fixed for the round.
3. Steps go in order. A person may act on the current step when they hold its role (for a
   project role: on that project), are not the raiser, and have not already approved
   another step of the same round (founder decision W5, never relaxed). The Super Admin may
   act on any step (recorded), but not on two steps of one request either. Someone holding
   an approver's leave hand-over (W6) may act for them on those days. A step nobody can act
   on waits and is shown to the Super Admin.
4. Approve -> next step; after the last step the request is approved. Reject or Clarify
   (comment required) -> back to the raiser, who may resubmit (a new round, same rule).
5. Each decision publishes `workflow.approval_decided.v1` for the owning module; each new
   current step publishes `workflow.approval_step_pending.v1` (for notifications).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection
from dataclasses import replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.principal import OrgKind, Principal
from app.platform.access.public import SUPER_ADMIN, in_scope, role_holders, user_roles
from app.platform.audit.public import record
from app.platform.workflow import alerts, delegations, rules

OPEN = ("pending", "clarification")
MODULE = "workflow"
VIEW_ALL = "workflow.view_all"


class InvalidRequest(ValueError):
    pass


# -- helpers ---------------------------------------------------------------------------------

REQUEST_COLUMNS = (
    "id, org_id, ladder, owner_module, subject_type, subject_id, title, warning, amount_paise,"
    " project_id, raised_by, policy_id, round, status, current_step, hold_reason, created_at,"
    " updated_at, decided_at"
)


def _request(db: Session, request_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = db.execute(
        text(
            f"SELECT {REQUEST_COLUMNS} FROM approval_requests WHERE id = :id"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"id": request_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def _steps(db: Session, request_id: uuid.UUID, round_: int | None = None) -> list[Any]:
    return list(
        db.execute(
            text(
                "SELECT round, step_no, role, project_scoped, status, skip_reason, acted_by,"
                " acted_at, comment, as_super_admin, on_behalf_of FROM approval_steps"
                " WHERE request_id = :r"
                " AND (CAST(:n AS integer) IS NULL OR round = :n) ORDER BY round, step_no"
            ),
            {"r": request_id, "n": round_},
        )
    )


def _log(
    db: Session,
    org_id: uuid.UUID,
    request_id: uuid.UUID,
    round_: int,
    action: str,
    *,
    actor: uuid.UUID | None,
    step_no: int | None = None,
    comment: str | None = None,
) -> None:
    db.execute(
        text(
            "INSERT INTO approval_actions (org_id, request_id, round, step_no, action, actor,"
            " comment) VALUES (:o, :r, :n, :s, :a, :u, :c)"
        ),
        {
            "o": org_id,
            "r": request_id,
            "n": round_,
            "s": step_no,
            "a": action,
            "u": actor,
            "c": comment,
        },
    )


def _clean(comment: str | None) -> str | None:
    value = (comment or "").strip()
    return value[:1000] or None


def _require_buyer(principal: Principal) -> None:
    if principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()


def _holders(
    db: Session, role: str, project_scoped: bool, project_id: uuid.UUID | None
) -> list[uuid.UUID]:
    if project_scoped:
        if project_id is None:
            return []
        return role_holders(db, role, scope_type="project", scope_id=project_id)
    return role_holders(db, role)


def holders_for(
    db: Session,
    role: str,
    project_scoped: bool,
    project_id: uuid.UUID | None,
    raiser: uuid.UUID,
) -> list[uuid.UUID]:
    """People who can act on a step (never the raiser)."""
    return [u for u in _holders(db, role, project_scoped, project_id) if u != raiser]


def _build_round(db: Session, req: Any, round_: int) -> None:
    """Write the chain of one round from the request's rule and amount, skipping the
    raiser's own roles, then move to the first step."""
    band = rules.band_for(rules.bands_of(db, req.policy_id), req.amount_paise)
    raiser_roles = user_roles(db, req.raised_by)
    off = req.ladder == "requisition" and not rules.requisition_approval_on(db, req.org_id)
    for n, role in enumerate(band.steps, start=1):
        skipped = off or role in raiser_roles
        why = "approval_off" if off else "raiser_role"
        db.execute(
            text(
                "INSERT INTO approval_steps (org_id, request_id, round, step_no, role,"
                " project_scoped, status, skip_reason) VALUES (:o, :r, :n, :s, :role, :ps,"
                " :st, :why)"
            ),
            {
                "o": req.org_id,
                "r": req.id,
                "n": round_,
                "s": n,
                "role": role,
                "ps": role in rules.PROJECT_ROLES,
                "st": "skipped" if skipped else "waiting",
                "why": why if skipped else None,
            },
        )
    _advance(db, req.org_id, req.id, round_, actor=None)


def _advance(
    db: Session, org_id: uuid.UUID, request_id: uuid.UUID, round_: int, *, actor: uuid.UUID | None
) -> None:
    nxt = db.execute(
        text(
            "SELECT step_no, role, project_scoped FROM approval_steps WHERE request_id = :r"
            " AND round = :n AND status = 'waiting' ORDER BY step_no LIMIT 1"
        ),
        {"r": request_id, "n": round_},
    ).first()
    req = _request(db, request_id)
    if nxt is None:
        db.execute(
            text(
                "UPDATE approval_requests SET status = 'approved', current_step = NULL,"
                " decided_at = now(), updated_at = now() WHERE id = :id"
            ),
            {"id": request_id},
        )
        _log(db, org_id, request_id, round_, "approved", actor=actor)
        _decided(db, req, "approved", actor)
        return
    db.execute(
        text(
            "UPDATE approval_steps SET status = 'pending' WHERE request_id = :r AND round = :n"
            " AND step_no = :s"
        ),
        {"r": request_id, "n": round_, "s": nxt.step_no},
    )
    db.execute(
        text("UPDATE approval_requests SET current_step = :s, updated_at = now() WHERE id = :id"),
        {"s": nxt.step_no, "id": request_id},
    )
    holders = [
        u for u in _holders(db, nxt.role, nxt.project_scoped, req.project_id) if u != req.raised_by
    ]
    if not holders:
        _log(db, org_id, request_id, round_, "no_approver", actor=None, step_no=nxt.step_no)
    publish(
        db,
        org_id=org_id,
        module=MODULE,
        event_type="workflow.approval_step_pending",
        version=1,
        payload={
            "request_id": str(request_id),
            "ladder": req.ladder,
            "owner_module": req.owner_module,
            "subject_type": req.subject_type,
            "subject_id": req.subject_id,
            "step_no": nxt.step_no,
            "role": nxt.role,
            "project_id": str(req.project_id) if req.project_id else None,
            "approver_user_ids": [str(u) for u in holders],
            "no_approver": not holders,
        },
    )
    # whoever holds an approver's hand-over today is told too (W6)
    approvers = list(holders) + [
        u for u in delegations.stand_ins(db, list(holders)) if u not in holders
    ]
    alerts.step_waiting(db, req, nxt.step_no, nxt.role, approvers)


def _decided(
    db: Session, req: Any, outcome: str, actor: uuid.UUID | None, note: str | None = None
) -> None:
    alerts.decided(db, req, outcome, actor, note)
    publish(
        db,
        org_id=req.org_id,
        module=MODULE,
        event_type="workflow.approval_decided",
        version=1,
        payload={
            "request_id": str(req.id),
            "ladder": req.ladder,
            "owner_module": req.owner_module,
            "subject_type": req.subject_type,
            "subject_id": req.subject_id,
            "outcome": outcome,
            "round": req.round,
            "raised_by": str(req.raised_by),
            "decided_by": str(actor) if actor else None,
        },
    )


# -- the owning module's side ----------------------------------------------------------------


def start(
    db: Session,
    actor: Principal,
    *,
    ladder: str,
    owner_module: str,
    subject_type: str,
    subject_id: str,
    amount_paise: int,
    project_id: uuid.UUID | None = None,
    title: str | None = None,
    warning: str | None = None,
) -> dict[str, Any]:
    """Start approval of one record. `actor` is the person who raised the record."""
    _require_buyer(actor)
    if ladder not in rules.LADDERS:
        raise InvalidRequest(f"ladder must be one of {', '.join(rules.LADDERS)}")
    if amount_paise < 0:
        raise InvalidRequest("the amount cannot be negative")
    if not owner_module or not subject_type or not subject_id:
        raise InvalidRequest("name the module, record type and record id")
    policy_id = rules.policy_for(db, actor.org_id, ladder, project_id)
    request_id = uuid.uuid4()
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO approval_requests (id, org_id, ladder, owner_module,"
                    " subject_type, subject_id, title, amount_paise, project_id, raised_by,"
                    " policy_id, warning) VALUES (:id, :o, :l, :m, :t, :s, :title, :a, :p, :u,"
                    " :pol, :warning)"
                ),
                {
                    "id": request_id,
                    "o": actor.org_id,
                    "l": ladder,
                    "m": owner_module,
                    "t": subject_type,
                    "s": str(subject_id),
                    "title": (title or "").strip()[:200] or None,
                    "a": amount_paise,
                    "p": project_id,
                    "u": actor.user_id,
                    "pol": policy_id,
                    "warning": (warning or "").strip()[:2000] or None,
                },
            )
    except IntegrityError as exc:
        raise Conflict("this record already has an approval in progress") from exc
    _log(db, actor.org_id, request_id, 1, "submitted", actor=actor.user_id)
    req = _request(db, request_id)
    _build_round(db, req, 1)
    record(
        db,
        org_id=actor.org_id,
        action="workflow.request_started",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="approval_request",
        subject_id=str(request_id),
        data={
            "ref": reference(title),
            "note": (title or "").partition(" \u2014 ")[2][:160] or None,
            "ladder": ladder,
            "owner_module": owner_module,
            "subject_id": str(subject_id),
        },
    )
    return view(db, request_id)


def resubmit(
    db: Session,
    actor: Principal,
    request_id: uuid.UUID,
    *,
    comment: str | None = None,
    amount_paise: int | None = None,
) -> dict[str, Any]:
    """The raiser answers a Clarify or Reject and sends the request again: a new round
    with the same rule (and the new amount, when the record was changed)."""
    req = _request(db, request_id, lock=True)
    if req.raised_by != actor.user_id:
        raise Forbidden()
    if req.status not in ("clarification", "rejected"):
        raise Conflict("only a request sent back or rejected can be resubmitted")
    if amount_paise is not None and amount_paise < 0:
        raise InvalidRequest("the amount cannot be negative")
    new_round = req.round + 1
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "UPDATE approval_requests SET status = 'pending', round = :n,"
                    " amount_paise = coalesce(:a, amount_paise), decided_at = NULL,"
                    " updated_at = now() WHERE id = :id"
                ),
                {"n": new_round, "a": amount_paise, "id": request_id},
            )
    except IntegrityError as exc:
        raise Conflict("this record already has another approval in progress") from exc
    _log(
        db,
        actor.org_id,
        request_id,
        new_round,
        "resubmitted",
        actor=actor.user_id,
        comment=_clean(comment),
    )
    _build_round(db, _request(db, request_id), new_round)
    return view(db, request_id)


def withdraw(
    db: Session, actor: Principal, request_id: uuid.UUID, *, reason: str | None = None
) -> dict[str, Any]:
    """The raiser (or the Super Admin) takes back a request that is still open."""
    req = _request(db, request_id, lock=True)
    if req.raised_by != actor.user_id and SUPER_ADMIN not in user_roles(db, actor.user_id):
        raise Forbidden()
    if req.status not in OPEN:
        raise Conflict("only an open request can be withdrawn")
    db.execute(
        text(
            "UPDATE approval_steps SET status = 'cancelled' WHERE request_id = :r AND round = :n"
            " AND status IN ('waiting', 'pending')"
        ),
        {"r": request_id, "n": req.round},
    )
    db.execute(
        text(
            "UPDATE approval_requests SET status = 'withdrawn', current_step = NULL,"
            " decided_at = now(), updated_at = now() WHERE id = :id"
        ),
        {"id": request_id},
    )
    _log(db, actor.org_id, request_id, req.round, "withdrawn", actor=actor.user_id,
         comment=_clean(reason))  # fmt: skip
    _decided(db, _request(db, request_id), "withdrawn", actor.user_id, _clean(reason))
    return view(db, request_id)


def set_hold(
    db: Session, actor: Principal, request_id: uuid.UUID, *, owner_module: str, reason: str
) -> None:
    """Block approval while the owning module says so (e.g. an invoice on GST hold or a
    3-way mismatch blocks payment approval). Only the module that owns the record."""
    req = _request(db, request_id, lock=True)
    if req.owner_module != owner_module:
        raise Forbidden()
    reason = (reason or "").strip()
    if not reason:
        raise InvalidRequest("give the reason for the hold")
    db.execute(
        text("UPDATE approval_requests SET hold_reason = :r, updated_at = now() WHERE id = :id"),
        {"r": reason[:500], "id": request_id},
    )
    _log(db, actor.org_id, request_id, req.round, "hold", actor=actor.user_id, comment=reason)


def release_hold(
    db: Session, actor: Principal, request_id: uuid.UUID, *, owner_module: str
) -> None:
    req = _request(db, request_id, lock=True)
    if req.owner_module != owner_module:
        raise Forbidden()
    if req.hold_reason is None:
        return
    db.execute(
        text("UPDATE approval_requests SET hold_reason = NULL, updated_at = now() WHERE id = :id"),
        {"id": request_id},
    )
    _log(db, actor.org_id, request_id, req.round, "hold_released", actor=actor.user_id)


def for_subject(
    db: Session, *, owner_module: str, subject_type: str, subject_id: str
) -> dict[str, Any] | None:
    """The latest approval request of one record, or None."""
    rid = db.scalar(
        text(
            "SELECT id FROM approval_requests WHERE owner_module = :m AND subject_type = :t"
            " AND subject_id = :s ORDER BY created_at DESC LIMIT 1"
        ),
        {"m": owner_module, "t": subject_type, "s": str(subject_id)},
    )
    return view(db, rid) if rid else None


# -- approvers' side -------------------------------------------------------------------------


def _approved_in_round(db: Session, req: Any, people: list[uuid.UUID]) -> bool:
    """Has any of these people approved a step of this round, themselves or through a
    hand-over (founder decision W5: one person never approves two steps of one request)?"""
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM approval_steps WHERE request_id = :r AND"
                " round = :n AND status = 'approved' AND (acted_by = ANY(CAST(:u AS uuid[]))"
                " OR on_behalf_of = ANY(CAST(:u AS uuid[]))))"
            ),
            {"r": req.id, "n": req.round, "u": [str(p) for p in people]},
        )
    )


def _holds(db: Session, principal: Principal, user_id: uuid.UUID, req: Any, step: Any) -> bool:
    """Does this person hold the step's role (for a project role: on the request's project)?"""
    if step.role not in user_roles(db, user_id):
        return False
    if not step.project_scoped:
        return True
    who = principal if user_id == principal.user_id else replace(principal, user_id=user_id)
    return req.project_id is not None and in_scope(db, who, "project", req.project_id)


def acting(db: Session, principal: Principal, req: Any, step: Any) -> tuple[bool, bool, Any]:
    """(may act, acts only as Super Admin, for whom through a hand-over or None) for the
    current step of an open request."""
    no = (False, False, None)
    if principal.org_kind is not OrgKind.BUYER or req.status != "pending":
        return no
    me = principal.user_id
    if me == req.raised_by or _approved_in_round(db, req, [me]):
        return no  # nobody approves their own request, nor two steps of one (W5, W8)
    if _holds(db, principal, me, req, step):
        return True, False, None
    for absent in delegations.standing_in_for(db, me):
        if absent == req.raised_by or _approved_in_round(db, req, [absent]):
            continue
        if _holds(db, principal, absent, req, step):
            return True, False, absent
    if SUPER_ADMIN in user_roles(db, me):
        return True, True, None
    return no


def can_act(db: Session, principal: Principal, req: Any, step: Any) -> tuple[bool, bool]:
    """(may act, acts only as Super Admin) for the current step of an open request."""
    allowed, as_sa, _ = acting(db, principal, req, step)
    return allowed, as_sa


def _current(db: Session, req: Any) -> Any:
    return db.execute(
        text(
            "SELECT step_no, role, project_scoped FROM approval_steps WHERE request_id = :r"
            " AND round = :n AND status = 'pending'"
        ),
        {"r": req.id, "n": req.round},
    ).first()


ACTIONS = ("approve", "reject", "clarify")


def reference(title: str | None) -> str | None:
    """The record a request is about: its title begins with the record's own number."""
    return title.split(" \u2014 ")[0].split(" - ")[0].strip()[:80] if title else None


def act(
    db: Session, principal: Principal, request_id: uuid.UUID, action: str, comment: str | None
) -> dict[str, Any]:
    if action not in ACTIONS:
        raise NotAvailable()
    req = _request(db, request_id, lock=True)
    if req.status != "pending":
        raise Conflict(f"this request is {req.status}; nothing to decide")
    step = _current(db, req)
    if step is None:  # pragma: no cover - a pending request always has a current step
        raise Conflict("this request has no step waiting")
    allowed, as_sa, for_whom = acting(db, principal, req, step)
    if not allowed:
        if not _visible(db, principal, req):
            raise NotAvailable()
        raise Forbidden()
    note = _clean(comment)
    if action in ("reject", "clarify") and not note:
        raise InvalidRequest("give a comment: the raiser needs to know why")
    if action == "approve" and req.hold_reason:
        raise Conflict(f"approval is on hold: {req.hold_reason}")
    status = {"approve": "approved", "reject": "rejected", "clarify": "clarify"}[action]
    db.execute(
        text(
            "UPDATE approval_steps SET status = :st, acted_by = :u, acted_at = now(),"
            " comment = :c, as_super_admin = :sa, on_behalf_of = :ob WHERE request_id = :r"
            " AND round = :n AND step_no = :s"
        ),
        {
            "st": status,
            "u": principal.user_id,
            "ob": for_whom,
            "c": note,
            "sa": as_sa,
            "r": request_id,
            "n": req.round,
            "s": step.step_no,
        },
    )
    _log(db, principal.org_id, request_id, req.round, action, actor=principal.user_id,
         step_no=step.step_no, comment=note)  # fmt: skip
    record(
        db,
        org_id=principal.org_id,
        action=f"workflow.step_{status}",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="approval_request",
        subject_id=str(request_id),
        data={
            "ref": reference(req.title),
            "note": note,
            "step_no": step.step_no,
            "steps": db.scalar(
                text("SELECT count(*) FROM approval_steps WHERE request_id = :r AND round = :n"),
                {"r": request_id, "n": req.round},
            ),
            "role": step.role,
            "as_super_admin": as_sa,
            "on_behalf_of": str(for_whom) if for_whom else None,
        },
    )
    if action == "approve":
        _advance(db, principal.org_id, request_id, req.round, actor=principal.user_id)
    else:
        db.execute(
            text(
                "UPDATE approval_steps SET status = 'cancelled' WHERE request_id = :r"
                " AND round = :n AND status = 'waiting'"
            ),
            {"r": request_id, "n": req.round},
        )
        new_status = "rejected" if action == "reject" else "clarification"
        db.execute(
            text(
                "UPDATE approval_requests SET status = :st, current_step = NULL,"
                " decided_at = CASE WHEN :rej THEN now() END, updated_at = now()"
                " WHERE id = :id"
            ),
            {"st": new_status, "rej": action == "reject", "id": request_id},
        )
        _decided(
            db,
            _request(db, request_id),
            "rejected" if action == "reject" else "clarification_requested",
            principal.user_id,
            note,
        )
    return view(db, request_id, principal)


# -- reads -----------------------------------------------------------------------------------


def _visible(db: Session, principal: Principal, req: Any) -> bool:
    if VIEW_ALL in principal.permissions or req.raised_by == principal.user_id:
        return True
    acted = db.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM approval_steps WHERE request_id = :r AND acted_by = :u)"
        ),
        {"r": req.id, "u": principal.user_id},
    )
    if acted:
        return True
    step = _current(db, req) if req.status == "pending" else None
    return step is not None and can_act(db, principal, req, step)[0]


def view(db: Session, request_id: uuid.UUID, principal: Principal | None = None) -> dict[str, Any]:
    req = _request(db, request_id)
    out: dict[str, Any] = dict(req._asdict())
    out["steps"] = [s._asdict() for s in _steps(db, request_id, req.round)]
    out["history"] = [
        dict(r)
        for r in db.execute(
            text(
                "SELECT round, step_no, action, actor, comment, created_at FROM approval_actions"
                " WHERE request_id = :r ORDER BY id"
            ),
            {"r": request_id},
        ).mappings()
    ]
    out["rule"] = rules.policy_view(db, req.policy_id)
    if principal is not None:
        step = _current(db, req) if req.status == "pending" else None
        mine, as_sa = can_act(db, principal, req, step) if step else (False, False)
        out["you_can_act"] = mine
        out["you_act_as_super_admin"] = as_sa
        out["you_raised_it"] = req.raised_by == principal.user_id
    return out


def signatures(db: Session, request_id: uuid.UUID) -> list[dict[str, Any]]:
    """Who approved each step of the last round, for a document that carries the approval."""
    req = _request(db, request_id)
    return [
        {
            "step_no": s.step_no,
            "role": s.role,
            "approved_by": str(s.acted_by),
            "on_behalf_of": str(s.on_behalf_of) if s.on_behalf_of else None,
            "approved_at": s.acted_at.isoformat(),
        }
        for s in _steps(db, request_id, req.round)
        if s.status == "approved"
    ]


def get(db: Session, principal: Principal, request_id: uuid.UUID) -> dict[str, Any]:
    req = _request(db, request_id)
    if not _visible(db, principal, req):
        raise NotAvailable()
    return view(db, request_id, principal)


def inbox(db: Session, principal: Principal, *, everyones: bool = False) -> list[dict[str, Any]]:
    """'Waiting for me': current steps this person may act on. For the Super Admin, also
    every current step nobody else can act on; with `everyones`, every one they could act on
    in somebody's place."""
    if principal.org_kind is not OrgKind.BUYER:
        return []
    roles = user_roles(db, principal.user_id)
    is_sa = SUPER_ADMIN in roles
    columns = ", ".join("r." + c.strip() for c in REQUEST_COLUMNS.split(","))
    rows = db.execute(
        text(
            f"SELECT {columns},"  # noqa: S608 - fixed column list, no user input
            " s.role AS step_role, s.project_scoped AS step_project_scoped"
            " FROM approval_requests r JOIN approval_steps s ON s.request_id = r.id"
            " AND s.round = r.round AND s.status = 'pending' WHERE r.status = 'pending'"
            " ORDER BY r.created_at"
        )
    ).all()
    out = []
    for row in rows:
        step = _StepView(row.step_role, row.step_project_scoped, row.current_step)
        allowed, as_sa = can_act(db, principal, row, step)
        if not allowed:
            continue
        if as_sa and not everyones:
            others = [
                u
                for u in _holders(db, step.role, step.project_scoped, row.project_id)
                if u not in (row.raised_by, principal.user_id)
            ]
            if others:
                continue  # someone else holds the role; the Super Admin is not asked
        item = {c.strip(): getattr(row, c.strip()) for c in REQUEST_COLUMNS.split(",")}
        item.update(
            step_role=step.role,
            you_act_as_super_admin=as_sa,
            no_other_approver=as_sa and is_sa and not everyones,
        )
        out.append(item)
    return out


class _StepView:
    def __init__(self, role: str, project_scoped: bool, step_no: int) -> None:
        self.role = role
        self.project_scoped = project_scoped
        self.step_no = step_no


def list_requests(
    db: Session,
    principal: Principal,
    *,
    status: str | None = None,
    ladder: str | None = None,
    mine: bool = False,
) -> list[dict[str, Any]]:
    """All requests (needs workflow.view_all), or only the ones this person raised."""
    if not mine and VIEW_ALL not in principal.permissions:
        raise Forbidden()
    rows = db.execute(
        text(
            f"SELECT {REQUEST_COLUMNS} FROM approval_requests"  # noqa: S608
            " WHERE (CAST(:s AS text) IS NULL OR status = :s)"
            " AND (CAST(:l AS text) IS NULL OR ladder = :l)"
            " AND (NOT :mine OR raised_by = :u) ORDER BY created_at DESC LIMIT 500"
        ),
        {"s": status, "l": ladder, "mine": mine, "u": principal.user_id},
    ).mappings()
    return [dict(r) for r in rows]


def summary(
    db: Session, principal: Principal, project_id: uuid.UUID | None = None
) -> dict[str, int]:
    """The four count boxes of the Approval Workflow screen (screen 17)."""
    row = (
        db.execute(
            text(
                "SELECT count(*) FILTER (WHERE status IN ('pending', 'clarification'))"
                " AS in_progress, count(*) FILTER (WHERE status = 'approved') AS approved,"
                " coalesce(sum(amount_paise) FILTER (WHERE status IN ('pending',"
                " 'clarification')), 0) AS value_in_approval_paise FROM approval_requests"
                " WHERE (CAST(:all AS boolean) OR raised_by = :u)"
                " AND (CAST(:p AS uuid) IS NULL OR project_id = :p)"
            ),
            {
                "all": VIEW_ALL in principal.permissions,
                "u": principal.user_id,
                "p": project_id,
            },
        )
        .mappings()
        .one()
    )
    mine = [
        r
        for r in inbox(db, principal)
        if project_id is None or str(r["project_id"]) == str(project_id)
    ]
    return {**{k: int(v) for k, v in row.items()}, "waiting_for_me": len(mine)}


def _still_to_sign(db: Session, principal: Principal) -> dict[uuid.UUID, list[Any]]:
    """The unsigned steps for this person's designations, by request."""
    steps: dict[uuid.UUID, list[Any]] = {}
    for step in db.execute(
        text(
            "SELECT s.request_id, s.step_no, s.role, s.project_scoped FROM approval_steps s"
            " JOIN approval_requests r ON r.id = s.request_id AND r.round = s.round"
            " WHERE r.status IN ('pending', 'clarification') AND s.role = ANY(:roles)"
            " AND s.status IN ('pending', 'waiting')"
        ),
        {"roles": list(user_roles(db, principal.user_id))},
    ):
        steps.setdefault(step.request_id, []).append(step)
    return steps


def approvals_summary(
    db: Session,
    principal: Principal,
    *,
    project_id: uuid.UUID | None = None,
    subjects: Collection[str] | None = None,
) -> dict[str, Any]:
    """O-11: the approvals still open, counted and valued, scoped as the inbox is.

    With `workflow.view_all`, the whole company. Otherwise the open requests this person
    may see: the ones they raised, acted on, can act on now, or will be asked to sign at a
    later step. Open = pending or waiting
    for clarification; `on_hold` counts open ones with a hold (GST and the like, which
    block approval). `waiting_for_me` is the person's own inbox. `waiting_on` counts the
    open ones by the designation whose turn it is; it names nobody. Amounts in paise.
    With `project_id`, that project's only; with `subjects`, only requests about these
    records."""
    empty: dict[str, Any] = {
        "scope": "none",
        "open": 0,
        "open_value_paise": 0,
        "pending": 0,
        "pending_value_paise": 0,
        "clarification": 0,
        "clarification_value_paise": 0,
        "on_hold": 0,
        "oldest_open_at": None,
        "by_ladder": {},
        "waiting_on": {},
        "waiting_for_me": 0,
        "waiting_for_me_value_paise": 0,
    }
    if principal.org_kind is not OrgKind.BUYER:
        return empty
    rows = db.execute(
        text(
            f"SELECT {REQUEST_COLUMNS} FROM approval_requests"  # noqa: S608 - fixed columns
            " WHERE status IN ('pending', 'clarification') ORDER BY created_at"
        )
    ).all()
    if project_id is not None:
        rows = [r for r in rows if r.project_id == project_id]
    if subjects is not None:
        rows = [r for r in rows if r.subject_id in subjects]
    everything = VIEW_ALL in principal.permissions
    later = {} if everything else _still_to_sign(db, principal)
    seen = [
        r
        for r in rows
        if everything
        or _visible(db, principal, r)
        or any(_holds(db, principal, principal.user_id, r, s) for s in later.get(r.id, ()))
    ]
    out = dict(empty)
    out["scope"] = "company" if everything else "mine"
    by_ladder: dict[str, dict[str, Any]] = {}
    for r in seen:
        amount = int(r.amount_paise or 0)
        out["open"] += 1
        out["open_value_paise"] += amount
        out[r.status] += 1
        out[f"{r.status}_value_paise"] += amount
        if r.hold_reason:
            out["on_hold"] += 1
        lad = by_ladder.setdefault(
            r.ladder, {"open": 0, "open_value_paise": 0, "waiting_on": {}, "waiting_for_me": 0}
        )
        lad["open"] += 1
        lad["open_value_paise"] += amount
    out["by_ladder"] = by_ladder
    turns = db.execute(
        text(
            "SELECT r.ladder, s.role, count(*) AS n FROM approval_steps s JOIN approval_requests r"
            " ON r.id = s.request_id AND r.round = s.round"
            " WHERE s.request_id = ANY(:ids) AND s.status = 'pending'"
            " GROUP BY r.ladder, s.role"
        ),
        {"ids": [r.id for r in seen]},
    ).all()
    waiting_on: Counter[str] = Counter()
    for t in turns:
        waiting_on[t.role] += int(t.n)
        by_ladder[t.ladder]["waiting_on"][t.role] = int(t.n)
    out["waiting_on"] = dict(waiting_on)
    out["oldest_open_at"] = seen[0].created_at.isoformat() if seen else None
    mine = waiting_for(db, principal, project_id=project_id, subjects=subjects)
    out["waiting_for_me"] = mine["count"]
    out["waiting_for_me_value_paise"] = mine["value_paise"]
    for ladder, count in mine["by_ladder"].items():
        if ladder in by_ladder:
            by_ladder[ladder]["waiting_for_me"] = count
    return out


def waiting_for(
    db: Session,
    principal: Principal,
    *,
    project_id: uuid.UUID | None = None,
    subjects: Collection[str] | None = None,
) -> dict[str, Any]:
    """O-11: how many approvals wait for this one person, and what they are worth (the
    "My approvals" inbox, including what only a Super Admin can approve)."""
    items = [
        i
        for i in inbox(db, principal)
        if (project_id is None or i["project_id"] == project_id)
        and (subjects is None or i["subject_id"] in subjects)
    ]
    return {
        "count": len(items),
        "value_paise": sum(int(i["amount_paise"] or 0) for i in items),
        "oldest_at": items[0]["created_at"].isoformat() if items else None,
        "by_ladder": dict(Counter(i["ladder"] for i in items)),
    }


def waiting_list(db: Session, principal: Principal) -> list[dict[str, Any]]:
    """The approvals this person may decide now, newest first, for the bell. A Super Admin
    may decide in anybody's place, so they have them all."""
    return [
        {
            "id": str(i["id"]),
            "ladder": i["ladder"],
            "project_id": i["project_id"],
            "amount_paise": i["amount_paise"],
            "reference": reference(i["title"]),
            "about": str(i["title"] or "").partition(" \u2014 ")[2],
        }
        for i in reversed(inbox(db, principal, everyones=True))
    ]
