"""Super Admin recovery (founder correction 22 Nov 2026, ADR-0014).

For an active organisation that has lost access to all its Super Admin accounts. Controls:

1. **Explicit authority.** Only platform users explicitly granted
   `access.recover_super_admin` (never a role default) can open or approve a case.
2. **Strong identity verification, recorded.** The opener records how the requester's
   identity and authority were verified (method, reference, documents checked, who
   verified). Stored on the case and in the audit log.
3. **Four eyes.** A different authorised platform user must approve (also a database
   CHECK constraint).
4. **Warning and cooling-off.** On approval every current Super Admin and the nominee are
   notified; nothing can complete during the 24-hour cancellation window, and any Super
   Admin can cancel.
5. **Possession of a verified contact.** The nominee must be an existing, active user of
   that organisation with a verified email or phone. After the window, the signed-in
   nominee requests an 8-digit code, sent to that contact: valid 30 minutes, single use,
   only its HMAC stored, a new code replaces the previous one, at most 3 requests per hour
   and 5 wrong entries per case.
6. **Audit.** Every step is an immutable audit event in the organisation's log.

The platform never gains access to the organisation's data through this process: it only
causes the Super Admin role to be granted to an existing member of the organisation, and
only when that member completes the final step themselves.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import tenant_session
from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.principal import Principal
from app.integrations.messaging import Messaging
from app.platform.access.service import SUPER_ADMIN, user_roles
from app.platform.audit.public import record
from app.platform.identity.public import org_users_brief, verified_contact
from app.platform.organisations.public import OrgStatus, get_status

MAX_ATTEMPTS = 5  # wrong code entries per case, across all codes


def _code_hash(settings: Settings, case_id: uuid.UUID, code: str) -> bytes:
    return hmac.new(
        settings.secret_key.encode(), f"recovery:{case_id}:{code}".encode(), hashlib.sha256
    ).digest()


def _case(db: Session, case_id: uuid.UUID) -> Any:
    row = (
        db.execute(text("SELECT * FROM super_admin_recovery_cases WHERE id = :c"), {"c": case_id})
        .mappings()
        .first()
    )
    if row is None:
        raise NotAvailable()
    return row


def _public(row: Any) -> dict[str, Any]:
    return {k: v for k, v in dict(row).items() if k not in ("code_hash", "attempts")}


def open_case(
    db: Session,
    actor: Principal,
    *,
    org_id: uuid.UUID,
    nominee_user_id: uuid.UUID,
    verification: dict[str, Any],
) -> dict[str, Any]:
    if get_status(db, org_id) is not OrgStatus.ACTIVE:
        raise Conflict("recovery applies to active organisations; use activation for new ones")
    nominee = next(
        (u for u in org_users_brief(db, org_id) if u["user_id"] == nominee_user_id), None
    )
    if nominee is None or nominee["status"] != "active" or not nominee["contact_verified"]:
        raise Conflict(
            "nominee must be an active member of the organisation with a verified email or phone"
        )
    case_id = uuid.uuid4()
    try:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO super_admin_recovery_cases (id, org_id, nominee_user_id,"
                    " verification, opened_by) VALUES (:id, :o, :n, CAST(:v AS jsonb), :a)"
                ),
                {
                    "id": case_id,
                    "o": org_id,
                    "n": nominee_user_id,
                    "v": json.dumps(verification),
                    "a": actor.user_id,
                },
            )
    except IntegrityError as exc:
        raise Conflict("this organisation already has a recovery case in progress") from exc
    record(
        db,
        org_id=org_id,
        action="access.recovery_opened",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="recovery_case",
        subject_id=str(case_id),
        data={"nominee": str(nominee_user_id), "verification": verification},
    )
    return _public(_case(db, case_id))


def approve_case(
    db: Session,
    actor: Principal,
    settings: Settings,
    messaging: Messaging,
    *,
    case_id: uuid.UUID,
) -> dict[str, Any]:
    """Second authorised person approves. No code is issued yet: the nominee requests one
    after the cancellation window, because codes live only 30 minutes."""
    case = _case(db, case_id)
    if case["status"] != "open":
        raise Conflict(f"case is {case['status']}")
    if case["opened_by"] == actor.user_id:
        raise Forbidden("a different authorised person must approve (four-eyes rule)")
    now = datetime.now(UTC)
    earliest = now + timedelta(hours=settings.recovery_waiting_hours)
    db.execute(
        text(
            "UPDATE super_admin_recovery_cases SET status = 'approved', approved_by = :a,"
            " approved_at = :now, earliest_completion_at = :e WHERE id = :c AND status = 'open'"
        ),
        {"a": actor.user_id, "now": now, "e": earliest, "c": case_id},
    )
    org_id = case["org_id"]
    nominee = next(
        u for u in org_users_brief(db, org_id) if u["user_id"] == case["nominee_user_id"]
    )
    admins = db.execute(text("SELECT * FROM access_super_admin_contacts(:o)"), {"o": org_id}).all()
    record(
        db,
        org_id=org_id,
        action="access.recovery_approved",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="recovery_case",
        subject_id=str(case_id),
        data={"earliest_completion_at": earliest.isoformat(), "super_admins_notified": len(admins)},
    )
    body = (
        f"GoXL approved a Super Admin recovery naming you (case {case_id}). After "
        f"{earliest:%Y-%m-%d %H:%M} UTC, sign in to Go Procurement Suite and request your "
        f"verification code; it will be valid for {settings.recovery_code_ttl_minutes} minutes."
    )
    _send(
        messaging,
        _opt(nominee["email"]),
        _opt(nominee["phone"]),
        "Super Admin recovery approved",
        body,
    )
    warning = (
        f"A Super Admin recovery for your organisation was approved by GoXL (case "
        f"{case_id}). It can complete after {earliest:%Y-%m-%d %H:%M} UTC. If this was "
        "not requested by your organisation, sign in and cancel it now."
    )
    for admin in admins:
        _send(messaging, admin.email, admin.phone, "Super Admin recovery approved", warning)
    return _public(_case(db, case_id))


def request_code(
    settings: Settings, messaging: Messaging, actor: Principal, *, case_id: uuid.UUID
) -> str:
    """Nominee only, after the cancellation window. Rate-limited; replaces any earlier code."""
    code = f"{secrets.randbelow(10**8):08d}"
    with tenant_session(org_id=actor.org_id, org_kind=actor.org_kind, user_id=actor.user_id) as db:
        result = str(
            db.scalar(
                text("SELECT access_recovery_issue_code(:c, :u, :h, :ttl, :rate, :max)"),
                {
                    "c": case_id,
                    "u": actor.user_id,
                    "h": _code_hash(settings, case_id, code),
                    "ttl": settings.recovery_code_ttl_minutes,
                    "rate": settings.recovery_code_requests_per_hour,
                    "max": MAX_ATTEMPTS,
                },
            )
        )
        if result != "ok":
            return result
        email, phone = verified_contact(db, actor.user_id)
        record(
            db,
            org_id=actor.org_id,
            action="access.recovery_code_issued",
            actor_user_id=actor.user_id,
            subject_type="recovery_case",
            subject_id=str(case_id),
            data={"valid_minutes": settings.recovery_code_ttl_minutes},
        )
    _send(
        messaging,
        email,
        phone,
        "Super Admin recovery code",
        f"Your Go Procurement Suite recovery code is {code} (case {case_id}). It is valid for "
        f"{settings.recovery_code_ttl_minutes} minutes and can be used once. Do not share it.",
    )
    return result


def _opt(value: object) -> str | None:
    return str(value) if value else None


def _send(
    messaging: Messaging, email: str | None, phone: str | None, subject: str, body: str
) -> None:
    if email:
        messaging.email.send_email(email, subject, body)
    elif phone:
        messaging.sms.send_sms(phone, body)


def cancel_case(db: Session, actor: Principal, *, case_id: uuid.UUID, reason: str | None) -> None:
    """Platform recovery officers, or any Super Admin of the organisation, may cancel."""
    case = _case(db, case_id)
    if not actor.is_platform and SUPER_ADMIN not in user_roles(db, actor.user_id):
        raise Forbidden("only a Super Admin can cancel a recovery case")
    if case["status"] not in ("open", "approved"):
        raise Conflict(f"case is {case['status']}")
    db.execute(
        text(
            "UPDATE super_admin_recovery_cases SET status = 'cancelled', cancelled_by = :a,"
            " cancelled_at = now(), cancel_reason = :r WHERE id = :c"
        ),
        {"a": actor.user_id, "r": reason, "c": case_id},
    )
    record(
        db,
        org_id=case["org_id"],
        action="access.recovery_cancelled",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="recovery_case",
        subject_id=str(case_id),
        data={"reason": reason, "by_platform": actor.is_platform},
    )


def accept_case(settings: Settings, actor: Principal, *, case_id: uuid.UUID, code: str) -> str:
    """Run by the nominee in their own transaction, so failed attempts are counted."""
    with tenant_session(org_id=actor.org_id, org_kind=actor.org_kind, user_id=actor.user_id) as db:
        result = str(
            db.scalar(
                text("SELECT access_recovery_accept(:c, :u, :h, :m)"),
                {
                    "c": case_id,
                    "u": actor.user_id,
                    "h": _code_hash(settings, case_id, code.strip()),
                    "m": MAX_ATTEMPTS,
                },
            )
        )
        if result == "ok":
            for action in ("access.recovery_completed", "access.super_admin_appointed"):
                record(
                    db,
                    org_id=actor.org_id,
                    action=action,
                    actor_user_id=actor.user_id,
                    subject_type="user",
                    subject_id=str(actor.user_id),
                    data={"via": "recovery", "case": str(case_id)},
                )
        elif result in ("invalid", "locked"):
            record(
                db,
                org_id=actor.org_id,
                action="access.recovery_code_rejected",
                actor_user_id=actor.user_id,
                subject_type="recovery_case",
                subject_id=str(case_id),
                data={"result": result},
            )
    return result


def own_case(db: Session, actor: Principal) -> dict[str, Any] | None:
    """The approved case that names the caller, so their page can offer the last step.

    Only what the nominee was already told when it was approved. Not who opened or approved
    it, nor how identity was verified; anybody else, and a case not yet approved, get None.
    """
    row = db.execute(
        text(
            "SELECT id, approved_at, earliest_completion_at,"
            " now() >= earliest_completion_at AS ready, attempts,"
            " CASE WHEN code_expires_at > now() THEN code_expires_at END AS code_valid_until"
            " FROM super_admin_recovery_cases"
            " WHERE org_id = :o AND nominee_user_id = :u AND status = 'approved'"
        ),
        {"o": actor.org_id, "u": actor.user_id},
    ).first()
    if row is None:
        return None
    return {
        "id": row.id,
        "approved_at": row.approved_at,
        "earliest_completion_at": row.earliest_completion_at,
        "ready": row.ready,
        "locked": row.attempts >= MAX_ATTEMPTS,
        "code_valid_until": row.code_valid_until,
    }


def list_cases(db: Session, org_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            text(
                "SELECT * FROM super_admin_recovery_cases WHERE org_id = :o ORDER BY opened_at DESC"
            ),
            {"o": org_id},
        )
        .mappings()
        .all()
    )
    return [_public(r) for r in rows]
