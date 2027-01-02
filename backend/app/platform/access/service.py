"""Permission resolution and guarded changes (deny by default).

Effective permissions of a user =
    UNION over the user's roles R, plus roles R explicitly inherits in this organisation:
        (global default of R + org grants for R) - org removals for R
        where the global default of Super Admin is every tenant permission of the installed
        modules (founder decision 25 Nov 2026: "Super Admin gets all rights by default")
    + user grant overrides
    - user deny overrides                      (deny always wins)
    restricted to permissions declared by installed modules, and to platform-only
    permissions for platform organisations / tenant permissions for everyone else.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.principal import OrgKind, Principal
from app.core.registry_state import get_registry
from app.platform.audit.public import record
from app.platform.identity.public import (
    contact_for_link,
    create_invited_user,
    issue_password_setup,
    tenant_users,
    user_status,
)
from app.platform.organisations.public import get_name

SUPER_ADMIN = "super_admin"
SCOPE_TYPES = ("project", "department", "site", "store")
# Removing these from the Super Admin role would leave an organisation without anyone
# able to administer it.
PROTECTED_SUPER_ADMIN_PERMISSIONS = frozenset({"access.manage", "organisations.configure"})


@dataclass
class Explanation:
    roles: list[str] = field(default_factory=list)
    inherited_roles: list[str] = field(default_factory=list)
    from_roles: dict[str, list[str]] = field(default_factory=dict)
    granted_overrides: list[str] = field(default_factory=list)
    denied_overrides: list[str] = field(default_factory=list)
    effective: list[str] = field(default_factory=list)


def _allowed_for_kind(org_kind: OrgKind) -> set[str]:
    perms = get_registry().permissions()
    if org_kind is OrgKind.PLATFORM:
        return {p for p, spec in perms.items() if spec.platform_only}
    if org_kind is OrgKind.BUYER:
        return {p for p, spec in perms.items() if not (spec.platform_only or spec.vendor_only)}
    return {p for p, spec in perms.items() if not spec.platform_only}


def _inheritance(db: Session, org_id: uuid.UUID) -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {}
    for row in db.execute(
        text("SELECT role_code, inherits_role_code FROM org_role_inheritance WHERE org_id = :o"),
        {"o": org_id},
    ):
        edges.setdefault(row.role_code, set()).add(row.inherits_role_code)
    return edges


def _expand(roles: Iterable[str], edges: dict[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(roles)
    while stack:
        r = stack.pop()
        if r in seen:
            continue
        seen.add(r)
        stack.extend(edges.get(r, ()))
    return seen


def role_permissions(db: Session, org_id: uuid.UUID, roles: Iterable[str]) -> dict[str, set[str]]:
    """Per role: global default adjusted by this organisation's designation defaults.

    Super Admin's global default is every tenant permission the installed modules declare
    (founder decision 25 Nov 2026), so it also covers modules added later. An organisation
    can still remove individual permissions from it; protected ones stay (see
    PROTECTED_SUPER_ADMIN_PERMISSIONS).
    """
    roles = list(roles)
    out: dict[str, set[str]] = {r: set() for r in roles}
    if not roles:
        return out
    if SUPER_ADMIN in out:
        out[SUPER_ADMIN] = set(_allowed_for_kind(OrgKind.BUYER))
    for row in db.execute(
        text(
            "SELECT role_code, permission_id FROM role_default_permissions"
            " WHERE role_code = ANY(:r)"
        ),
        {"r": roles},
    ):
        out[row.role_code].add(row.permission_id)
    for row in db.execute(
        text(
            "SELECT role_code, permission_id, granted FROM org_role_permissions"
            " WHERE org_id = :o AND role_code = ANY(:r)"
        ),
        {"o": org_id, "r": roles},
    ):
        (out[row.role_code].add if row.granted else out[row.role_code].discard)(row.permission_id)
    return out


def user_roles(db: Session, user_id: uuid.UUID) -> set[str]:
    return set(
        db.scalars(text("SELECT role_code FROM user_roles WHERE user_id = :u"), {"u": user_id})
    )


def explain(
    db: Session, *, org_id: uuid.UUID, org_kind: OrgKind, user_id: uuid.UUID
) -> Explanation:
    roles = user_roles(db, user_id)
    expanded = _expand(roles, _inheritance(db, org_id))
    by_role = role_permissions(db, org_id, expanded)
    perms: set[str] = set().union(*by_role.values()) if by_role else set()
    grants: set[str] = set()
    denies: set[str] = set()
    for row in db.execute(
        text("SELECT permission_id, effect FROM user_permission_overrides WHERE user_id = :u"),
        {"u": user_id},
    ):
        (grants if row.effect == "grant" else denies).add(row.permission_id)
    effective = ((perms | grants) - denies) & _allowed_for_kind(org_kind)
    return Explanation(
        roles=sorted(roles),
        inherited_roles=sorted(expanded - roles),
        from_roles={r: sorted(p) for r, p in sorted(by_role.items())},
        granted_overrides=sorted(grants),
        denied_overrides=sorted(denies),
        effective=sorted(effective),
    )


def effective_permissions(
    db: Session, *, org_id: uuid.UUID, org_kind: OrgKind, user_id: uuid.UUID
) -> frozenset[str]:
    return frozenset(explain(db, org_id=org_id, org_kind=org_kind, user_id=user_id).effective)


# -- scopes --------------------------------------------------------------------------------


def in_scope(db: Session, principal: Principal, scope_type: str, scope_id: uuid.UUID) -> bool:
    """Deny by default. Super Admin covers the whole organisation (documented, JM p.5)."""
    if scope_type not in SCOPE_TYPES:
        raise ValueError(f"unknown scope type {scope_type!r}")
    if SUPER_ADMIN in user_roles(db, principal.user_id):
        return True
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM user_scopes WHERE user_id = :u AND scope_type = :t"
                " AND (scope_id IS NULL OR scope_id = :i))"
            ),
            {"u": principal.user_id, "t": scope_type, "i": scope_id},
        )
    )


def limited_to(db: Session, principal: Principal, scope_type: str) -> set[uuid.UUID] | None:
    """The only departments (or stores, ...) this person was limited to. None: no limit set.

    Unlike `in_scope`, silence is not a refusal: a limit narrows what a role already sees."""
    if scope_type not in SCOPE_TYPES:
        raise ValueError(f"unknown scope type {scope_type!r}")
    if SUPER_ADMIN in user_roles(db, principal.user_id):
        return None
    ids = set(
        db.scalars(
            text("SELECT scope_id FROM user_scopes WHERE user_id = :u AND scope_type = :t"),
            {"u": principal.user_id, "t": scope_type},
        )
    )
    return None if not ids or None in ids else ids


def role_holders(
    db: Session, role: str, *, scope_type: str | None = None, scope_id: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Active users of the current organisation who hold `role`; with a scope, only those
    whose scopes cover it (used by the approval engine to find who can act on a step)."""
    if scope_type is not None and scope_type not in SCOPE_TYPES:
        raise ValueError(f"unknown scope type {scope_type!r}")
    sql = (
        "SELECT ur.user_id FROM user_roles ur WHERE ur.role_code = :r"
        " AND identity_user_active(ur.user_id)"
    )
    if scope_type is not None:
        sql += (
            " AND EXISTS (SELECT 1 FROM user_scopes s WHERE s.user_id = ur.user_id"
            " AND s.scope_type = :t AND (s.scope_id IS NULL OR s.scope_id = :i))"
        )
    return list(db.scalars(text(sql), {"r": role, "t": scope_type, "i": scope_id}))


def buyer_role_codes(db: Session) -> set[str]:
    """Codes of the roles a buyer company can give its people."""
    return set(db.scalars(text("SELECT code FROM system_roles WHERE org_kind = 'buyer'")))


# -- vendor registrant ---------------------------------------------------------------------

VENDOR = "vendor"
VENDOR_ADMIN = "vendor_admin"


def _require_vendor_context(db: Session) -> None:
    if db.scalar(text("SELECT current_setting('app.org_kind', true)")) != "vendor":
        raise Forbidden("vendor roles can only be assigned inside a vendor organisation")


def assign_vendor_registrant(db: Session, *, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Give the person who registers a vendor organisation (or will claim it) the Vendor and
    Vendor Admin roles.

    Called only when the vendor organisation is created, in its own tenant context and in
    the same transaction, so the user can only ever be that first user. Refused for any
    organisation that already has users with roles.
    """
    _require_vendor_context(db)
    if db.scalar(text("SELECT EXISTS (SELECT 1 FROM user_roles WHERE org_id = :o)"), {"o": org_id}):
        raise Conflict("vendor organisation already has a registered user")
    for role in (VENDOR, VENDOR_ADMIN):
        db.execute(
            text("INSERT INTO user_roles (org_id, user_id, role_code) VALUES (:o, :u, :r)"),
            {"o": org_id, "u": user_id, "r": role},
        )


def add_vendor_member(db: Session, actor: Principal, *, user_id: uuid.UUID, admin: bool) -> None:
    """A Vendor Admin adds a colleague (a user just created in the same vendor
    organisation): Vendor role, plus Vendor Admin when asked. Audited."""
    _require_vendor_context(db)
    if VENDOR_ADMIN not in user_roles(db, actor.user_id):
        raise Forbidden("only a Vendor Admin can add colleagues")
    roles = [VENDOR, VENDOR_ADMIN] if admin else [VENDOR]
    for role in roles:
        db.execute(
            text(
                "INSERT INTO user_roles (org_id, user_id, role_code, granted_by)"
                " VALUES (:o, :u, :r, :a)"
            ),
            {"o": actor.org_id, "u": user_id, "r": role, "a": actor.user_id},
        )
    record(
        db,
        org_id=actor.org_id,
        action="access.roles_changed",
        actor_user_id=actor.user_id,
        subject_type="user",
        subject_id=str(user_id),
        data={"before": [], "after": roles, "added": roles, "removed": []},
    )


# -- guarded changes -------------------------------------------------------------------------


def _lock(db: Session, org_id: uuid.UUID) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('access:' || :o))"), {"o": str(org_id)})


def _actor_permissions(db: Session, actor: Principal) -> frozenset[str]:
    """Re-resolve from the database, never trusting the cached principal for grants."""
    return effective_permissions(
        db, org_id=actor.org_id, org_kind=actor.org_kind, user_id=actor.user_id
    )


def _check_target(db: Session, actor: Principal, user_id: uuid.UUID) -> None:
    if user_id == actor.user_id:
        raise Forbidden("you cannot change your own access")
    if user_status(db, user_id) is None:  # RLS: invisible if in another organisation
        raise NotAvailable()


def _check_grantable(db: Session, actor: Principal, permissions: set[str]) -> None:
    known = get_registry().permissions()
    unknown = sorted(p for p in permissions if p not in known)
    if unknown:
        raise Conflict(f"unknown permissions: {unknown}")
    platform_only = sorted(p for p in permissions if known[p].platform_only)
    if platform_only:
        raise Forbidden(f"platform-only permissions cannot be granted here: {platform_only}")
    missing = sorted(permissions - _actor_permissions(db, actor))
    if missing:
        raise Forbidden(f"you cannot grant permissions you do not hold: {missing}")


def _roles_for_kind(db: Session, org_kind: OrgKind) -> set[str]:
    return set(
        db.scalars(text("SELECT code FROM system_roles WHERE org_kind = :k"), {"k": org_kind.value})
    )


def _check_roles_assignable(db: Session, actor: Principal, roles: set[str]) -> None:
    valid = _roles_for_kind(db, actor.org_kind)
    invalid = sorted(roles - valid)
    if invalid:
        raise Conflict(f"unknown or non-assignable roles: {invalid}")
    by_role = role_permissions(db, actor.org_id, _expand(roles, _inheritance(db, actor.org_id)))
    needed = set().union(*by_role.values()) if by_role else set()
    missing = sorted(needed - _actor_permissions(db, actor))
    if missing:
        raise Forbidden(f"you cannot assign a role with permissions you do not hold: {missing}")


def _active_super_admin_count(db: Session, org_id: uuid.UUID) -> int:
    """Super Admins whose accounts are active (RLS limits this to the caller's org)."""
    return int(
        db.scalar(
            text(
                "SELECT count(*) FROM user_roles WHERE org_id = :o AND role_code = 'super_admin'"
                " AND identity_user_active(user_id)"
            ),
            {"o": org_id},
        )
        or 0
    )


def _require_super_admin(db: Session, actor: Principal, what: str) -> None:
    """Only an existing Super Admin may appoint, remove, disable or enable Super Admins."""
    if SUPER_ADMIN not in user_roles(db, actor.user_id):
        raise Forbidden(f"only a Super Admin can {what}")


def set_roles(db: Session, actor: Principal, *, user_id: uuid.UUID, roles: set[str]) -> None:
    """Assign roles. Appointing or removing a Super Admin is an organisation-level act
    reserved to existing Super Admins (the platform appoints only the first one)."""
    _check_target(db, actor, user_id)
    _lock(db, actor.org_id)
    current = user_roles(db, user_id)
    added, removed = roles - current, current - roles
    if SUPER_ADMIN in added | removed:
        _require_super_admin(db, actor, "appoint or remove Super Admins")
    if added:
        _check_roles_assignable(db, actor, added)
    if (
        SUPER_ADMIN in removed
        and user_active(db, user_id)
        and _active_super_admin_count(db, actor.org_id) <= 1
    ):
        raise Conflict("cannot remove the last active Super Admin")
    for role in sorted(removed):
        db.execute(
            text("DELETE FROM user_roles WHERE user_id = :u AND role_code = :r"),
            {"u": user_id, "r": role},
        )
    for role in sorted(added):
        db.execute(
            text(
                "INSERT INTO user_roles (org_id, user_id, role_code, granted_by)"
                " VALUES (:o, :u, :r, :a)"
            ),
            {"o": actor.org_id, "u": user_id, "r": role, "a": actor.user_id},
        )
    if added or removed:
        record(
            db,
            org_id=actor.org_id,
            action="access.roles_changed",
            actor_user_id=actor.user_id,
            subject_type="user",
            subject_id=str(user_id),
            data={
                "before": sorted(current),
                "after": sorted(roles),
                "added": sorted(added),
                "removed": sorted(removed),
            },
        )
    for action, changed in (
        ("access.super_admin_appointed", SUPER_ADMIN in added),
        ("access.super_admin_removed", SUPER_ADMIN in removed),
    ):
        if changed:
            record(
                db,
                org_id=actor.org_id,
                action=action,
                actor_user_id=actor.user_id,
                subject_type="user",
                subject_id=str(user_id),
                data={"via": "access_control"},
            )


def user_active(db: Session, user_id: uuid.UUID) -> bool:
    return bool(db.scalar(text("SELECT identity_user_active(:u)"), {"u": user_id}))


def set_user_status(
    db: Session, actor: Principal, *, user_id: uuid.UUID, status: str, reason: str | None
) -> None:
    """Enable or disable (suspend) an account. Disabling revokes its sessions. The last
    active Super Admin can never be disabled (checked here and in the database)."""
    if status not in ("active", "disabled"):
        raise Conflict("status must be active or disabled")
    _check_target(db, actor, user_id)
    is_admin = SUPER_ADMIN in user_roles(db, user_id)
    if is_admin:
        _require_super_admin(db, actor, "disable or enable a Super Admin")
    before = "active" if user_active(db, user_id) else "disabled"
    if before == status:
        return
    try:
        with db.begin_nested():
            db.execute(text("SELECT access_set_user_status(:u, :s)"), {"u": user_id, "s": status})
    except DBAPIError as exc:
        raise Conflict(_db_message(exc, "status change refused")) from exc
    record(
        db,
        org_id=actor.org_id,
        action="access.user_disabled" if status == "disabled" else "access.user_enabled",
        actor_user_id=actor.user_id,
        subject_type="user",
        subject_id=str(user_id),
        data={"before": before, "after": status, "reason": reason, "super_admin": is_admin},
    )


def _db_message(exc: DBAPIError, default: str) -> str:
    diag = getattr(exc.orig, "diag", None)
    return str(getattr(diag, "message_primary", None) or default)


def set_overrides(
    db: Session, actor: Principal, *, user_id: uuid.UUID, grant: set[str], deny: set[str]
) -> None:
    if grant & deny:
        raise Conflict(f"permission both granted and denied: {sorted(grant & deny)}")
    _check_target(db, actor, user_id)
    if grant:
        _check_grantable(db, actor, grant)
    known = get_registry().permissions()
    unknown = sorted(p for p in deny if p not in known)
    if unknown:
        raise Conflict(f"unknown permissions: {unknown}")
    before = {
        r.permission_id: r.effect
        for r in db.execute(
            text("SELECT permission_id, effect FROM user_permission_overrides WHERE user_id = :u"),
            {"u": user_id},
        )
    }
    db.execute(text("DELETE FROM user_permission_overrides WHERE user_id = :u"), {"u": user_id})
    for perm, effect in [
        *((p, "grant") for p in sorted(grant)),
        *((p, "deny") for p in sorted(deny)),
    ]:
        db.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                " effect, updated_by) VALUES (:o, :u, :p, :e, :a)"
            ),
            {"o": actor.org_id, "u": user_id, "p": perm, "e": effect, "a": actor.user_id},
        )
    after = {**{p: "grant" for p in grant}, **{p: "deny" for p in deny}}
    if before != after:
        record(
            db,
            org_id=actor.org_id,
            action="access.overrides_changed",
            actor_user_id=actor.user_id,
            subject_type="user",
            subject_id=str(user_id),
            data={"before": before, "after": after},
        )


def set_role_defaults(
    db: Session, actor: Principal, *, role: str, grant: set[str], revoke: set[str]
) -> None:
    """Company-specific designation defaults for `role` in the actor's organisation."""
    if role not in _roles_for_kind(db, actor.org_kind):
        raise Conflict(f"unknown role {role!r}")
    if grant & revoke:
        raise Conflict("permission both granted and revoked")
    if role == SUPER_ADMIN and revoke & PROTECTED_SUPER_ADMIN_PERMISSIONS:
        raise Conflict("Super Admin must keep access.manage and organisations.configure")
    if role in user_roles(db, actor.user_id):
        raise Forbidden("you cannot change the defaults of a role you hold")
    if grant:
        _check_grantable(db, actor, grant)
    known = get_registry().permissions()
    if any(p not in known for p in revoke):
        raise Conflict("unknown permissions in revoke")
    before = role_permissions(db, actor.org_id, [role])[role]
    for perm, granted in [
        *((p, True) for p in sorted(grant)),
        *((p, False) for p in sorted(revoke)),
    ]:
        db.execute(
            text(
                "INSERT INTO org_role_permissions (org_id, role_code, permission_id, granted,"
                " updated_by) VALUES (:o, :r, :p, :g, :a) ON CONFLICT (org_id, role_code,"
                " permission_id) DO UPDATE SET granted = excluded.granted,"
                " updated_by = excluded.updated_by, updated_at = now()"
            ),
            {"o": actor.org_id, "r": role, "p": perm, "g": granted, "a": actor.user_id},
        )
    after = role_permissions(db, actor.org_id, [role])[role]
    if before != after:
        record(
            db,
            org_id=actor.org_id,
            action="access.role_defaults_changed",
            actor_user_id=actor.user_id,
            subject_type="role",
            subject_id=role,
            data={"before": sorted(before), "after": sorted(after)},
        )


def set_inheritance(db: Session, actor: Principal, *, role: str, inherits: set[str]) -> None:
    """Explicit inheritance only. Super Admin authority can never be inherited."""
    valid = _roles_for_kind(db, actor.org_kind)
    if role not in valid or not inherits <= valid:
        raise Conflict("unknown role")
    if SUPER_ADMIN in inherits:
        raise Forbidden("Super Admin authority cannot be inherited; assign it explicitly")
    if role in inherits:
        raise Conflict("a role cannot inherit itself")
    if role in user_roles(db, actor.user_id):
        raise Forbidden("you cannot change the inheritance of a role you hold")
    edges = _inheritance(db, actor.org_id)
    edges[role] = set(inherits)
    if role in _expand(inherits, edges):
        raise Conflict("inheritance cycle")
    _check_roles_assignable(db, actor, set(inherits))
    before = sorted(_inheritance(db, actor.org_id).get(role, set()))
    db.execute(
        text("DELETE FROM org_role_inheritance WHERE org_id = :o AND role_code = :r"),
        {"o": actor.org_id, "r": role},
    )
    for parent in sorted(inherits):
        db.execute(
            text(
                "INSERT INTO org_role_inheritance (org_id, role_code, inherits_role_code)"
                " VALUES (:o, :r, :p)"
            ),
            {"o": actor.org_id, "r": role, "p": parent},
        )
    if before != sorted(inherits):
        record(
            db,
            org_id=actor.org_id,
            action="access.inheritance_changed",
            actor_user_id=actor.user_id,
            subject_type="role",
            subject_id=role,
            data={"before": before, "after": sorted(inherits)},
        )


def set_scopes(
    db: Session, actor: Principal, *, user_id: uuid.UUID, scopes: list[tuple[str, uuid.UUID | None]]
) -> None:
    _check_target(db, actor, user_id)
    if any(t not in SCOPE_TYPES for t, _ in scopes):
        raise Conflict(f"scope type must be one of {SCOPE_TYPES}")
    before = sorted(
        (r.scope_type, str(r.scope_id))
        for r in db.execute(
            text("SELECT scope_type, scope_id FROM user_scopes WHERE user_id = :u"), {"u": user_id}
        )
    )
    db.execute(text("DELETE FROM user_scopes WHERE user_id = :u"), {"u": user_id})
    for scope_type, scope_id in sorted(set(scopes), key=lambda s: (s[0], str(s[1]))):
        db.execute(
            text(
                "INSERT INTO user_scopes (org_id, user_id, scope_type, scope_id)"
                " VALUES (:o, :u, :t, :i)"
            ),
            {"o": actor.org_id, "u": user_id, "t": scope_type, "i": scope_id},
        )
    after = sorted((t, str(i)) for t, i in set(scopes))
    if before != after:
        record(
            db,
            org_id=actor.org_id,
            action="access.scopes_changed",
            actor_user_id=actor.user_id,
            subject_type="user",
            subject_id=str(user_id),
            data={"before": before, "after": after},
        )


def designation_names(db: Session) -> dict[str, str]:
    """What this company calls each role, where it has renamed one."""
    rows = db.execute(text("SELECT role_code, name FROM org_role_names")).all()
    return {r.role_code: r.name for r in rows}


def people_roles(db: Session) -> dict[uuid.UUID, list[str]]:
    """Everyone in this company -> the codes of their roles."""
    out: dict[uuid.UUID, list[str]] = {}
    for r in db.execute(text("SELECT user_id, role_code FROM user_roles ORDER BY role_code")):
        out.setdefault(r.user_id, []).append(r.role_code)
    return out


def role_names(db: Session) -> dict[str, str]:
    """Every role a buyer company can give -> what this company calls it, in name order."""
    rows = db.execute(text("SELECT code, name FROM system_roles WHERE org_kind = 'buyer'")).all()
    named = {r.code: r.name for r in rows} | designation_names(db)
    return dict(sorted(named.items(), key=lambda x: x[1].lower()))


def rename_designations(db: Session, actor: Principal, names: dict[str, str]) -> dict[str, str]:
    """Rename designations (Organisation Setup & Rules, screen 3).

    Only the label moves. The thirteen role codes are fixed - permissions, approval chains
    and the whole of access are keyed on them - but what a company *calls* a role is its
    own business. An empty name puts the system name back.
    """
    assignable = _roles_for_kind(db, actor.org_kind)
    unknown = sorted(set(names) - assignable)
    if unknown:
        raise Conflict(f"unknown or non-assignable roles: {unknown}")
    for role, name in names.items():
        label = name.strip()
        if label:
            db.execute(
                text(
                    "INSERT INTO org_role_names (org_id, role_code, name, updated_by)"
                    " VALUES (:o, :r, :n, :a) ON CONFLICT (org_id, role_code) DO UPDATE"
                    " SET name = EXCLUDED.name, updated_by = EXCLUDED.updated_by,"
                    " updated_at = now()"
                ),
                {"o": actor.org_id, "r": role, "n": label, "a": actor.user_id},
            )
        else:
            db.execute(text("DELETE FROM org_role_names WHERE role_code = :r"), {"r": role})
    record(
        db,
        org_id=actor.org_id,
        action="access.designations_renamed",
        actor_user_id=actor.user_id,
        data={"roles": sorted(names)},
    )
    return designation_names(db)


# -- the Users & Access Control screen --------------------------------------------------------

INVITE_LINK_TTL_MINUTES = 7 * 24 * 60


@dataclass(frozen=True)
class InvitedUser:
    """`token` goes into the set-password link and is delivered to the person. It is
    never returned to the administrator: the reference screen shows each user's password
    to the Super Admin, and production does not (screen 5, production note)."""

    user_id: uuid.UUID
    email: str | None
    phone: str | None
    token: str


def _roles_by_user(db: Session) -> dict[uuid.UUID, list[str]]:
    rows = db.execute(text("SELECT user_id, role_code FROM user_roles ORDER BY role_code")).all()
    out: dict[uuid.UUID, list[str]] = {}
    for row in rows:
        out.setdefault(row.user_id, []).append(row.role_code)
    return out


def _scopes_by_user(db: Session) -> dict[uuid.UUID, list[dict[str, str | None]]]:
    rows = db.execute(
        text("SELECT user_id, scope_type, scope_id FROM user_scopes ORDER BY scope_type")
    ).all()
    out: dict[uuid.UUID, list[dict[str, str | None]]] = {}
    for row in rows:
        out.setdefault(row.user_id, []).append(
            {"type": row.scope_type, "id": str(row.scope_id) if row.scope_id else None}
        )
    return out


def own_access(db: Session, actor: Principal) -> dict[str, Any]:
    """The caller's own name, company, roles and effective permissions."""
    roles = user_roles(db, actor.user_id)
    renamed = designation_names(db)
    names = db.execute(
        text("SELECT code, name FROM system_roles WHERE code = ANY(:r) ORDER BY name"),
        {"r": sorted(roles)},
    ).all()
    me = next((u for u in tenant_users(db) if u["user_id"] == actor.user_id), None)
    return {
        "user_id": actor.user_id,
        "full_name": me["full_name"] if me else None,
        "org_id": actor.org_id,
        "org_kind": actor.org_kind.value,
        "org_name": get_name(db, actor.org_id),
        "roles": [{"code": r.code, "name": renamed.get(r.code, r.name)} for r in names],
        "permissions": sorted(actor.permissions),
    }


def org_users(db: Session) -> list[dict[str, Any]]:
    """The accounts list of the Users & Access Control screen: every user of the caller's
    own organisation (RLS), with roles and scopes. Never credentials.

    Roles and scopes are read in one query each rather than per user, so the list costs
    three queries whatever the size of the company.
    """
    roles = _roles_by_user(db)
    scopes = _scopes_by_user(db)
    out: list[dict[str, Any]] = []
    for user in tenant_users(db):
        user_id = user["user_id"]
        assert isinstance(user_id, uuid.UUID)
        out.append({**user, "roles": roles.get(user_id, []), "scopes": scopes.get(user_id, [])})
    return out


def invite_user(
    db: Session,
    actor: Principal,
    *,
    full_name: str,
    email: str | None,
    phone: str | None,
    roles: set[str],
    scopes: list[tuple[str, uuid.UUID | None]],
) -> InvitedUser:
    """Create a colleague who sets their own password through a single-use link.

    No password is chosen here and none is shown. The roles are checked against what the
    actor may assign before anything is written, so a failed invitation leaves no user.
    """
    if not (email or phone):
        raise Conflict("an email address or phone number is required to send the link")
    _check_roles_assignable(db, actor, roles)
    if any(t not in SCOPE_TYPES for t, _ in scopes):
        raise Conflict(f"scope type must be one of {SCOPE_TYPES}")
    user_id = create_invited_user(
        db, org_id=actor.org_id, full_name=full_name, email=email, phone=phone
    )
    if roles:
        set_roles(db, actor, user_id=user_id, roles=roles)
    for scope_type, scope_id in sorted(set(scopes), key=lambda s: (s[0], str(s[1]))):
        db.execute(
            text(
                "INSERT INTO user_scopes (org_id, user_id, scope_type, scope_id)"
                " VALUES (:o, :u, :t, :i) ON CONFLICT DO NOTHING"
            ),
            {"o": actor.org_id, "u": user_id, "t": scope_type, "i": scope_id},
        )
    token = issue_password_setup(
        db, user_id=user_id, org_id=actor.org_id, ttl_minutes=INVITE_LINK_TTL_MINUTES
    )
    record(
        db,
        org_id=actor.org_id,
        action="access.user_invited",
        actor_user_id=actor.user_id,
        subject_type="user",
        subject_id=str(user_id),
        data={"roles": sorted(roles), "scopes": [[t, str(i)] for t, i in scopes]},
    )
    return InvitedUser(user_id, email, phone, token)


def reissue_password_setup(db: Session, actor: Principal, *, user_id: uuid.UUID) -> InvitedUser:
    """ "Generate a new password" of the reference screen, as production does it: a fresh
    single-use link, never a password anyone can read."""
    _check_target(db, actor, user_id)
    email, phone = contact_for_link(db, user_id)
    if not (email or phone):
        raise Conflict("this account has no email address or phone number to send a link to")
    token = issue_password_setup(
        db, user_id=user_id, org_id=actor.org_id, ttl_minutes=INVITE_LINK_TTL_MINUTES
    )
    record(
        db,
        org_id=actor.org_id,
        action="access.password_setup_reissued",
        actor_user_id=actor.user_id,
        subject_type="user",
        subject_id=str(user_id),
    )
    return InvitedUser(user_id, email, phone, token)


def grant_scope(
    db: Session, actor: Principal, *, user_id: uuid.UUID, scope_type: str, scope_id: uuid.UUID
) -> bool:
    """Add one scope without touching the others, for a module that assigns people to a
    thing it owns (a project, a site). `set_scopes` replaces the whole set and would wipe
    scopes the caller knows nothing about. Returns True if the scope was new."""
    _check_target(db, actor, user_id)
    if scope_type not in SCOPE_TYPES:
        raise Conflict(f"scope type must be one of {SCOPE_TYPES}")
    added = db.scalar(
        text(
            "INSERT INTO user_scopes (org_id, user_id, scope_type, scope_id)"
            " VALUES (:o, :u, :t, :i) ON CONFLICT DO NOTHING RETURNING user_id"
        ),
        {"o": actor.org_id, "u": user_id, "t": scope_type, "i": scope_id},
    )
    if added is not None:
        record(
            db,
            org_id=actor.org_id,
            action="access.scope_granted",
            actor_user_id=actor.user_id,
            subject_type="user",
            subject_id=str(user_id),
            data={"scope_type": scope_type, "scope_id": str(scope_id)},
        )
    return added is not None


def revoke_scope(
    db: Session, actor: Principal, *, user_id: uuid.UUID, scope_type: str, scope_id: uuid.UUID
) -> bool:
    """Remove one scope, leaving the rest. Returns True if there was one."""
    _check_target(db, actor, user_id)
    if scope_type not in SCOPE_TYPES:
        raise Conflict(f"scope type must be one of {SCOPE_TYPES}")
    gone = db.scalar(
        text(
            "DELETE FROM user_scopes WHERE user_id = :u AND scope_type = :t"
            " AND scope_id = :i RETURNING user_id"
        ),
        {"u": user_id, "t": scope_type, "i": scope_id},
    )
    if gone is not None:
        record(
            db,
            org_id=actor.org_id,
            action="access.scope_revoked",
            actor_user_id=actor.user_id,
            subject_type="user",
            subject_id=str(user_id),
            data={"scope_type": scope_type, "scope_id": str(scope_id)},
        )
    return gone is not None


# -- bootstrap --------------------------------------------------------------------------------


def assign_initial_super_admin(
    db: Session, *, org_id: uuid.UUID, user_id: uuid.UUID, actor: Principal
) -> None:
    """Platform context only; enforced again by the database function."""
    if not actor.is_platform:
        raise Forbidden()
    db.execute(
        text("SELECT access_assign_initial_super_admin(:o, :u, :a)"),
        {"o": org_id, "u": user_id, "a": actor.user_id},
    )
    record(
        db,
        org_id=org_id,
        action="access.initial_super_admin_assigned",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="user",
        subject_id=str(user_id),
    )
