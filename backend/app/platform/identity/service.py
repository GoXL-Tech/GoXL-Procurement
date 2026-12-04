"""Identity operations. Pre-authentication steps run in their own transaction (no tenant
context) and use SECURITY DEFINER functions; once the user's organisation is known the
transaction switches to that tenant context and ordinary RLS applies.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import set_tenant_context, tenant_session
from app.core.principal import OrgKind
from app.integrations.messaging import Messaging
from app.platform.audit.public import record
from app.platform.identity import security

MAX_OTP_ATTEMPTS = 5
MAX_OTP_PER_HOUR = 5
MAX_LOGIN_FAILURES = 10
LOCK_MINUTES = 15


class OtpStatus(StrEnum):
    OK = "ok"
    INVALID = "invalid"
    EXPIRED = "expired"
    LOCKED = "locked"


@dataclass(frozen=True)
class VerifiedContact:
    channel: str
    destination: str


@dataclass(frozen=True)
class SessionInfo:
    session_id: uuid.UUID
    user_id: uuid.UUID
    org_id: uuid.UUID
    org_kind: OrgKind


@dataclass(frozen=True)
class LoginResult:
    token: str
    user_id: uuid.UUID
    org_id: uuid.UUID
    org_kind: OrgKind
    expires_at: datetime


# -- OTP sign-up verification ----------------------------------------------------------


def request_otp(
    settings: Settings, messaging: Messaging, *, channel: str, destination: str
) -> uuid.UUID | None:
    """Create and send a code. Returns None if the destination's hourly limit is reached."""
    dest = security.normalise_contact(channel, destination)
    challenge_id = uuid.uuid4()
    code = security.new_otp_code()
    with tenant_session(org_id=None, org_kind=None) as db:
        created = db.scalar(
            text("SELECT identity_otp_create(:id, :channel, :dest, 'signup', :hash, :ttl, :max)"),
            {
                "id": challenge_id,
                "channel": channel,
                "dest": dest,
                "hash": security.otp_hash(settings.secret_key, challenge_id, code),
                "ttl": settings.otp_ttl_minutes,
                "max": MAX_OTP_PER_HOUR,
            },
        )
    if not created:
        return None
    body = (
        f"Your Go Procurement Suite verification code is {code}. "
        f"It expires in {settings.otp_ttl_minutes} minutes. Do not share it."
    )
    if channel == "email":
        messaging.email.send_email(dest, "Your verification code", body)
    else:
        messaging.sms.send_sms(dest, body)
    return challenge_id


def verify_otp(
    settings: Settings, *, challenge_id: uuid.UUID, code: str
) -> tuple[OtpStatus, str | None]:
    """Check a code. On success returns a single-use signup ticket."""
    ticket = security.new_token()
    with tenant_session(org_id=None, org_kind=None) as db:
        status = db.scalar(
            text("SELECT identity_otp_verify(:id, :hash, :ticket, :ttl, :max)"),
            {
                "id": challenge_id,
                "hash": security.otp_hash(settings.secret_key, challenge_id, code.strip()),
                "ticket": security.token_hash(ticket),
                "ttl": settings.signup_ticket_ttl_minutes,
                "max": MAX_OTP_ATTEMPTS,
            },
        )
    result = OtpStatus(str(status))
    return result, ticket if result is OtpStatus.OK else None


def consume_signup_ticket(db: Session, ticket: str) -> VerifiedContact | None:
    """Single use. Called by registration (organisations / vendors) in their transaction."""
    row = db.execute(
        text("SELECT channel, destination FROM identity_ticket_consume(:h)"),
        {"h": security.token_hash(ticket)},
    ).first()
    return VerifiedContact(row.channel, row.destination) if row else None


# -- users -------------------------------------------------------------------------------


def create_user(
    db: Session,
    *,
    org_id: uuid.UUID,
    full_name: str,
    password: str,
    email: str | None = None,
    phone: str | None = None,
    verified: VerifiedContact | None = None,
) -> uuid.UUID:
    """Create a user in `org_id`. The caller's transaction must be in that tenant context."""
    email = security.normalise_contact("email", email) if email else None
    phone = security.normalise_contact("sms", phone) if phone else None
    if verified is not None:
        if verified.channel == "email":
            email = verified.destination
        else:
            phone = verified.destination
    if not (email or phone):
        raise security.InvalidInput("an email address or phone number is required")
    security.check_password_policy(password, [i for i in (email, phone) if i])
    user_id = uuid.uuid4()
    now = datetime.now(UTC)
    db.execute(
        text(
            "INSERT INTO users (id, org_id, full_name, email, phone, email_verified_at,"
            " phone_verified_at) VALUES (:id, :org, :name, :email, :phone, :ev, :pv)"
        ),
        {
            "id": user_id,
            "org": org_id,
            "name": full_name.strip(),
            "email": email,
            "phone": phone,
            "ev": now if verified and verified.channel == "email" else None,
            "pv": now if verified and verified.channel == "sms" else None,
        },
    )
    db.execute(
        text("INSERT INTO user_credentials (user_id, org_id, password_hash) VALUES (:u, :o, :h)"),
        {"u": user_id, "o": org_id, "h": security.hash_password(password)},
    )
    record(
        db,
        org_id=org_id,
        action="identity.user_created",
        subject_type="user",
        subject_id=str(user_id),
    )
    return user_id


def create_invited_user(
    db: Session,
    *,
    org_id: uuid.UUID,
    full_name: str,
    email: str | None = None,
    phone: str | None = None,
) -> uuid.UUID:
    """Create a user who has no usable password yet; they set one via a setup link."""
    return create_user(
        db,
        org_id=org_id,
        full_name=full_name,
        password=security.new_token() + security.new_token(),
        email=email,
        phone=phone,
    )


def issue_password_setup(
    db: Session, *, user_id: uuid.UUID, org_id: uuid.UUID, ttl_minutes: int
) -> str:
    """Single-use set-password token (same mechanism as reset). Caller delivers it."""
    token = security.new_token()
    db.execute(
        text(
            "INSERT INTO password_reset_tokens (id, user_id, org_id, token_hash, expires_at)"
            " VALUES (:id, :u, :o, :h, now() + make_interval(mins => :ttl))"
        ),
        {
            "id": uuid.uuid4(),
            "u": user_id,
            "o": org_id,
            "h": security.token_hash(token),
            "ttl": ttl_minutes,
        },
    )
    record(
        db,
        org_id=org_id,
        action="identity.password_setup_issued",
        subject_type="user",
        subject_id=str(user_id),
    )
    return token


def user_status(db: Session, user_id: uuid.UUID) -> str | None:
    """Status of a user visible in the current tenant context, else None."""
    status = db.scalar(text("SELECT status FROM users WHERE id = :u"), {"u": user_id})
    return str(status) if status is not None else None


def contact_for_link(db: Session, user_id: uuid.UUID) -> tuple[str | None, str | None]:
    """(email, phone) of a user visible in the current tenant context, verified or not.

    `verified_contact` deliberately hides an address nobody has confirmed yet. This is for
    the opposite case: sending an invitation or set-password link, which is the very thing
    that confirms it. Published because `users` is this module's table — a module that
    needs a colleague's address asks for it here rather than reading the table.
    """
    row = db.execute(text("SELECT email, phone FROM users WHERE id = :u"), {"u": user_id}).first()
    return (row.email, row.phone) if row else (None, None)


def verified_contact(db: Session, user_id: uuid.UUID) -> tuple[str | None, str | None]:
    """(verified email, verified phone) of a user visible in the current tenant context."""
    row = db.execute(
        text(
            "SELECT CASE WHEN email_verified_at IS NOT NULL THEN email END AS email,"
            " CASE WHEN phone_verified_at IS NOT NULL THEN phone END AS phone"
            " FROM users WHERE id = :u"
        ),
        {"u": user_id},
    ).first()
    return (row.email, row.phone) if row else (None, None)


def tenant_users(db: Session) -> list[dict[str, object]]:
    """Users of the organisation in the current tenant context (RLS): name, contact,
    status and whether the contact is verified. Never credentials."""
    rows = db.execute(
        text(
            "SELECT id AS user_id, full_name, email, phone, status,"
            " (email_verified_at IS NOT NULL OR phone_verified_at IS NOT NULL) AS verified,"
            " created_at FROM users WHERE org_id = app_current_org() ORDER BY created_at"
        )
    ).mappings()
    return [dict(r) for r in rows]


def org_users_brief(db: Session, org_id: uuid.UUID) -> list[dict[str, object]]:
    """Platform context only (enforced by the database function)."""
    rows = (
        db.execute(text("SELECT * FROM identity_org_users_brief(:o)"), {"o": org_id})
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


# -- login, sessions ---------------------------------------------------------------------


def login(
    settings: Settings, *, identifier: str, password: str, user_agent: str | None = None
) -> LoginResult | None:
    """Verify credentials and open a session. None for any failure (no enumeration)."""
    ident = security.normalise_identifier(identifier)
    with tenant_session(org_id=None, org_kind=None) as db:
        row = db.execute(text("SELECT * FROM identity_login_lookup(:i)"), {"i": ident}).first()
        if row is None:
            security.verify_password(None, password)  # equalise timing
            return None
        now = datetime.now(UTC)
        locked = row.locked_until is not None and row.locked_until > now
        ok = security.verify_password(row.password_hash, password)
        set_tenant_context(
            db, org_id=row.org_id, org_kind=OrgKind(row.org_kind), user_id=row.user_id
        )
        if locked or row.user_status != "active" or not ok:
            if not ok and not locked:
                db.execute(
                    text(
                        "UPDATE user_credentials SET failed_attempts = failed_attempts + 1,"
                        " locked_until = CASE WHEN failed_attempts + 1 >= :max"
                        "   THEN now() + make_interval(mins => :mins) ELSE locked_until END"
                        " WHERE user_id = :u"
                    ),
                    {"u": row.user_id, "max": MAX_LOGIN_FAILURES, "mins": LOCK_MINUTES},
                )
            record(
                db,
                org_id=row.org_id,
                action="identity.login_failed",
                subject_type="user",
                subject_id=str(row.user_id),
                data={
                    "reason": "locked"
                    if locked
                    else ("disabled" if row.user_status != "active" else "password")
                },
            )
            return None
        db.execute(
            text(
                "UPDATE user_credentials SET failed_attempts = 0, locked_until = NULL"
                " WHERE user_id = :u"
            ),
            {"u": row.user_id},
        )
        token = security.new_token()
        expires = now + timedelta(hours=settings.session_ttl_hours)
        db.execute(
            text(
                "INSERT INTO sessions (id, user_id, org_id, token_hash, expires_at, user_agent)"
                " VALUES (:id, :u, :o, :h, :exp, :ua)"
            ),
            {
                "id": uuid.uuid4(),
                "u": row.user_id,
                "o": row.org_id,
                "h": security.token_hash(token),
                "exp": expires,
                "ua": (user_agent or "")[:400] or None,
            },
        )
        record(
            db,
            org_id=row.org_id,
            action="identity.login",
            subject_type="user",
            subject_id=str(row.user_id),
        )
        return LoginResult(token, row.user_id, row.org_id, OrgKind(row.org_kind), expires)


def resolve_session(token: str) -> SessionInfo | None:
    with tenant_session(org_id=None, org_kind=None) as db:
        row = db.execute(
            text("SELECT * FROM identity_session_resolve(:h)"),
            {"h": security.token_hash(token)},
        ).first()
    if row is None:
        return None
    return SessionInfo(row.session_id, row.user_id, row.org_id, OrgKind(row.org_kind))


def logout(info: SessionInfo) -> None:
    with tenant_session(org_id=info.org_id, org_kind=info.org_kind, user_id=info.user_id) as db:
        db.execute(
            text("UPDATE sessions SET revoked_at = now() WHERE id = :id AND revoked_at IS NULL"),
            {"id": info.session_id},
        )
        record(
            db,
            org_id=info.org_id,
            action="identity.logout",
            subject_type="user",
            subject_id=str(info.user_id),
        )


# -- password reset ----------------------------------------------------------------------


def request_password_reset(settings: Settings, messaging: Messaging, *, identifier: str) -> None:
    """Always succeeds from the caller's point of view (no enumeration)."""
    ident = security.normalise_identifier(identifier)
    with tenant_session(org_id=None, org_kind=None) as db:
        row = db.execute(text("SELECT * FROM identity_login_lookup(:i)"), {"i": ident}).first()
        if row is None or row.user_status != "active":
            return
        set_tenant_context(
            db, org_id=row.org_id, org_kind=OrgKind(row.org_kind), user_id=row.user_id
        )
        token = security.new_token()
        db.execute(
            text(
                "INSERT INTO password_reset_tokens (id, user_id, org_id, token_hash, expires_at)"
                " VALUES (:id, :u, :o, :h, now() + make_interval(mins => :ttl))"
            ),
            {
                "id": uuid.uuid4(),
                "u": row.user_id,
                "o": row.org_id,
                "h": security.token_hash(token),
                "ttl": settings.password_reset_ttl_minutes,
            },
        )
        record(
            db,
            org_id=row.org_id,
            action="identity.password_reset_requested",
            subject_type="user",
            subject_id=str(row.user_id),
        )
        contact = str(row.contact)
    link = f"{settings.public_base_url}/reset-password#token={token}"
    body = (
        f"A password reset was requested for your Go Procurement Suite account. "
        f"Open {link} within {settings.password_reset_ttl_minutes} minutes. "
        "If you did not ask for this, ignore this message."
    )
    if "@" in contact:
        messaging.email.send_email(contact, "Reset your password", body)
    else:
        messaging.sms.send_sms(contact, body)


def confirm_password_reset(*, token: str, new_password: str) -> bool:
    with tenant_session(org_id=None, org_kind=None) as db:
        row = db.execute(
            text("SELECT * FROM identity_reset_consume(:h)"), {"h": security.token_hash(token)}
        ).first()
        if row is None:
            return False
        set_tenant_context(db, org_id=row.org_id, org_kind=None, user_id=row.user_id)
        user = db.execute(
            text("SELECT email, phone FROM users WHERE id = :u"), {"u": row.user_id}
        ).one()
        security.check_password_policy(new_password, [i for i in (user.email, user.phone) if i])
        db.execute(
            text(
                "UPDATE user_credentials SET password_hash = :h, password_changed_at = now(),"
                " failed_attempts = 0, locked_until = NULL WHERE user_id = :u"
            ),
            {"h": security.hash_password(new_password), "u": row.user_id},
        )
        db.execute(
            text(
                "UPDATE sessions SET revoked_at = now() WHERE user_id = :u AND revoked_at IS NULL"
            ),
            {"u": row.user_id},
        )
        record(
            db,
            org_id=row.org_id,
            action="identity.password_reset",
            subject_type="user",
            subject_id=str(row.user_id),
        )
    return True
