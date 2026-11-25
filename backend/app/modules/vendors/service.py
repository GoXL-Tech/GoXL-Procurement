"""Vendor registration, global verification (Layer A) and buyer relationships (Layer B).

Every status change is written to an append-only history table and to the audit log.
Status rules (ADR-0004; anything not listed is refused with 409):

Layer A — set only by a Platform Administrator
    pending_verification -> approved            (approve)
    approved             -> suspended           (suspend, reason required)
    suspended            -> approved            (reinstate)
    any except blacklisted -> blacklisted       (blacklist, reason required)

Layer B — per buyer
    (none) | rejected | inactive -> invited     buyer invites            (vendors.manage)
    invited -> pending_approval | inactive      vendor accepts / declines
    info_requested -> pending_approval          vendor answers
    pending_approval -> approved | rejected | info_requested            (approver)
    info_requested -> approved | rejected                               (approver)
    approved -> suspended, suspended -> approved                        (approver)
    any open status -> inactive                                         (approver)

Approving or reinstating a relationship needs the vendor to be platform-verified, so an
unverified vendor can never become eligible (founder review 22 Nov).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.db import tenant_session
from app.core.errors import Conflict, NotAvailable
from app.core.events import publish
from app.core.principal import Principal
from app.modules.vendors import compliance
from app.platform.access.public import assign_vendor_registrant
from app.platform.audit.public import record
from app.platform.identity.public import consume_signup_ticket, create_user
from app.platform.organisations.public import (
    CompanyProfile,
    OrgStatus,
    activate,
    create_registered_organisation,
    get_name,
    get_status,
)

VENDOR_KINDS = ("material_supplier", "service_provider", "both")
VENDOR_TYPES = ("manufacturer", "trader", "stockist", "fabricator", "distributor")
MAX_CATEGORIES = 30
_CATEGORY = re.compile(r"^[a-z0-9][a-z0-9 &/().,+_-]{0,59}$")


class TicketInvalid(Exception):
    pass


class Duplicate(Exception):
    pass


class InvalidVendorData(ValueError):
    pass


# -- shared helpers -----------------------------------------------------------------------


def normalise_categories(values: Iterable[str]) -> list[str]:
    """Lower-case, single-spaced, de-duplicated labels. Category codes will be shared with
    the Material and Service Masters once BRG-O2 is decided; until then they are labels."""
    out: list[str] = []
    for raw in values:
        value = " ".join(raw.split()).lower()
        if not value:
            continue
        if not _CATEGORY.match(value):
            raise InvalidVendorData(f"invalid category {raw!r}")
        if value not in out:
            out.append(value)
    if len(out) > MAX_CATEGORIES:
        raise InvalidVendorData(f"at most {MAX_CATEGORIES} categories")
    return out


def _db_message(exc: DBAPIError, default: str) -> str:
    diag = getattr(exc.orig, "diag", None)
    return str(getattr(diag, "message_primary", None) or default)


def _constraint(exc: IntegrityError) -> str:
    return str(getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or "")


# -- registration (self-service, ADR-0002) ------------------------------------------------


@dataclass(frozen=True)
class VendorDetails:
    legal_name: str
    gstin: str
    vendor_kind: str
    product_categories: list[str] = field(default_factory=list)
    service_categories: list[str] = field(default_factory=list)
    pan: str | None = None
    vendor_type: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    payment_terms: str | None = None
    certificates: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Registered:
    org_id: uuid.UUID
    user_id: uuid.UUID


def _check_details(d: VendorDetails) -> tuple[list[str], list[str]]:
    if d.vendor_kind not in VENDOR_KINDS:
        raise InvalidVendorData(f"vendor kind must be one of {', '.join(VENDOR_KINDS)}")
    if d.vendor_type is not None and d.vendor_type not in VENDOR_TYPES:
        raise InvalidVendorData(f"vendor type must be one of {', '.join(VENDOR_TYPES)}")
    products = normalise_categories(d.product_categories)
    services = normalise_categories(d.service_categories)
    if not products and not services:
        raise InvalidVendorData("choose at least one product or service category")  # BR-101
    return products, services


def register_vendor(
    *, ticket: str, full_name: str, password: str, details: VendorDetails
) -> Registered:
    """One transaction: consume the signup ticket, create the vendor organisation
    (pending verification), its global profile, the registering user with the Vendor
    role, and the first verification-history row. Any failure rolls everything back,
    including the ticket, so the vendor can correct the form and retry."""
    products, services = _check_details(details)
    try:
        with tenant_session(org_id=None, org_kind=None) as db:
            contact = consume_signup_ticket(db, ticket)
            if contact is None:
                raise TicketInvalid()
            # Validates GSTIN / PAN format and PAN-in-GSTIN; switches to the new org context.
            org_id = create_registered_organisation(
                db,
                kind="vendor",
                profile=CompanyProfile(
                    legal_name=details.legal_name,
                    gstin=details.gstin,
                    pan=details.pan,
                    address=details.address,
                    city=details.city,
                    state=details.state,
                    contact_name=details.contact_name,
                    contact_email=details.contact_email,
                    contact_phone=details.contact_phone,
                ),
            )
            user_id = create_user(
                db, org_id=org_id, full_name=full_name, password=password, verified=contact
            )
            assign_vendor_registrant(db, org_id=org_id, user_id=user_id)
            db.execute(
                text(
                    "INSERT INTO vendor_profiles (org_id, display_name, gstin, pan,"
                    " contact_name, contact_email, contact_phone, address, city, state,"
                    " vendor_kind, vendor_type, product_categories, service_categories,"
                    " payment_terms, certificates) VALUES (:o, :n, :g, :p, :cn, :ce, :cp,"
                    " :addr, :city, :state, :kind, :type, :prod, :serv, :terms, :certs)"
                ),
                {
                    "o": org_id,
                    "n": details.legal_name.strip(),
                    "g": details.gstin.strip().upper(),
                    "p": details.pan.strip().upper() if details.pan else None,
                    "cn": details.contact_name,
                    "ce": details.contact_email,
                    "cp": details.contact_phone,
                    "addr": details.address,
                    "city": details.city,
                    "state": details.state,
                    "kind": details.vendor_kind,
                    "type": details.vendor_type,
                    "prod": products,
                    "serv": services,
                    "terms": details.payment_terms,
                    "certs": [c.strip() for c in details.certificates if c.strip()],
                },
            )
            db.execute(
                text(
                    "INSERT INTO vendor_verification_history (org_id, to_status, actor_user_id)"
                    " VALUES (:o, 'pending_verification', :u)"
                ),
                {"o": org_id, "u": user_id},
            )
            record(
                db,
                org_id=org_id,
                action="vendors.registered",
                actor_user_id=user_id,
                actor_org_id=org_id,
                subject_type="vendor",
                subject_id=str(org_id),
                data={"vendor_kind": details.vendor_kind},
            )
    except IntegrityError as exc:
        constraint = _constraint(exc)
        if "gstin" in constraint:
            raise Duplicate("a vendor with this GSTIN is already registered") from exc
        if "email" in constraint or "phone" in constraint:
            raise Duplicate("an account with this email or phone already exists") from exc
        raise
    return Registered(org_id, user_id)


# -- vendor: own profile and relationships --------------------------------------------------

PROFILE_COLUMNS = (
    "org_id, display_name, gstin, pan, contact_name, contact_email, contact_phone, address,"
    " city, state, vendor_kind, vendor_type, product_categories, service_categories,"
    " payment_terms, certificates, verification_status, verification_reason, verified_at,"
    " created_at, updated_at"
)
EDITABLE = (
    "contact_name",
    "contact_email",
    "contact_phone",
    "address",
    "city",
    "state",
    "vendor_kind",
    "vendor_type",
    "product_categories",
    "service_categories",
    "payment_terms",
    "certificates",
)


def _profile(db: Session, vendor_org_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(f"SELECT {PROFILE_COLUMNS} FROM vendor_profiles WHERE org_id = :o"),  # noqa: S608
            {"o": vendor_org_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotAvailable()
    return dict(row)


def own_profile(db: Session, principal: Principal) -> dict[str, Any]:
    return _profile(db, principal.org_id)


def update_own_profile(
    db: Session, principal: Principal, changes: dict[str, Any]
) -> dict[str, Any]:
    """Contact, address, kind, type, categories, terms and certificates. Legal name,
    GSTIN and PAN are not editable here: changing them must return the vendor to
    verification (D15), which needs the documents flow."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise Conflict(f"fields not editable: {sorted(unknown)}")
    if not changes:
        return own_profile(db, principal)
    current = own_profile(db, principal)
    merged = {**current, **changes}
    if merged["vendor_kind"] not in VENDOR_KINDS:
        raise InvalidVendorData(f"vendor kind must be one of {', '.join(VENDOR_KINDS)}")
    if merged["vendor_type"] is not None and merged["vendor_type"] not in VENDOR_TYPES:
        raise InvalidVendorData(f"vendor type must be one of {', '.join(VENDOR_TYPES)}")
    for key in ("product_categories", "service_categories"):
        if key in changes:
            changes[key] = normalise_categories(changes[key] or [])
    if "certificates" in changes:
        changes["certificates"] = [c.strip() for c in changes["certificates"] or [] if c.strip()]
    products = changes.get("product_categories", current["product_categories"])
    services = changes.get("service_categories", current["service_categories"])
    if not products and not services:
        raise InvalidVendorData("choose at least one product or service category")
    sets = ", ".join(f"{k} = :{k}" for k in changes)
    db.execute(
        text(f"UPDATE vendor_profiles SET {sets}, updated_at = now() WHERE org_id = :o"),  # noqa: S608
        {**changes, "o": principal.org_id},
    )
    record(
        db,
        org_id=principal.org_id,
        action="vendors.profile_updated",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="vendor",
        subject_id=str(principal.org_id),
        data={"fields": sorted(changes)},
    )
    return own_profile(db, principal)


def own_verification_history(db: Session, principal: Principal) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT from_status, to_status, reason, created_at FROM vendor_verification_history"
            " WHERE org_id = :o ORDER BY id"
        ),
        {"o": principal.org_id},
    ).mappings()
    return [dict(r) for r in rows]


def own_relationships(db: Session, principal: Principal) -> list[dict[str, Any]]:
    """What the vendor sees of each buyer relationship: buyer name, status, the buyer's
    categories and payment terms, and the reason for the last change. RLS limits rows to
    this vendor; nothing about other vendors or other buyers is visible."""
    rows = db.execute(
        text(
            "SELECT id, org_id AS buyer_org_id, buyer_name, status, initiated_by, categories,"
            " payment_terms, status_reason, created_at, updated_at"
            " FROM buyer_vendor_relationships WHERE vendor_org_id = :v ORDER BY buyer_name"
        ),
        {"v": principal.org_id},
    ).mappings()
    return [dict(r) for r in rows]


def respond(
    db: Session, principal: Principal, *, relationship_id: uuid.UUID, action: str, note: str | None
) -> str:
    """accept / decline an invitation, or respond to a request for information."""
    try:
        with db.begin_nested():
            row = db.execute(
                text(
                    "SELECT buyer_org_id, from_status, to_status"
                    " FROM vendors_respond(:r, :a, :n, :u)"
                ),
                {"r": relationship_id, "a": action, "n": note, "u": principal.user_id},
            ).one()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "P0002":
            raise NotAvailable() from exc
        raise Conflict(_db_message(exc, "not allowed")) from exc
    # Audited in the vendor's own log; the buyer sees the change in its relationship history.
    record(
        db,
        org_id=principal.org_id,
        action=f"vendors.invitation_{action}" if action != "respond" else "vendors.info_provided",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="vendor_relationship",
        subject_id=str(relationship_id),
        data={"buyer_org_id": str(row.buyer_org_id), "from": row.from_status, "to": row.to_status},
    )
    return str(row.to_status)


# -- platform: Layer A verification ---------------------------------------------------------

LAYER_A = {
    "approve": ({"pending_verification"}, "approved"),
    "suspend": ({"approved"}, "suspended"),
    "reinstate": ({"suspended"}, "approved"),
    "blacklist": ({"pending_verification", "approved", "suspended"}, "blacklisted"),
}
REASON_REQUIRED = {"suspend", "blacklist", "reject", "request_info", "deactivate"}


def platform_list(db: Session, status: str | None) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT org_id, display_name, gstin, pan, city, state, vendor_kind, vendor_type,"
            " product_categories, service_categories, verification_status, created_at"
            " FROM vendor_profiles WHERE CAST(:s AS text) IS NULL OR verification_status = :s"
            " ORDER BY created_at"
        ),
        {"s": status},
    ).mappings()
    return [dict(r) for r in rows]


def platform_get(db: Session, vendor_org_id: uuid.UUID) -> dict[str, Any]:
    profile = _profile(db, vendor_org_id)
    history = db.execute(
        text(
            "SELECT from_status, to_status, reason, actor_user_id, created_at"
            " FROM vendor_verification_history WHERE org_id = :o ORDER BY id"
        ),
        {"o": vendor_org_id},
    ).mappings()
    return {**profile, "history": [dict(r) for r in history]}


def change_verification(
    db: Session, actor: Principal, *, vendor_org_id: uuid.UUID, action: str, reason: str | None
) -> str:
    allowed_from, to = LAYER_A[action]
    if action in REASON_REQUIRED and not (reason and reason.strip()):
        raise Conflict("a reason is required")
    current = db.scalar(
        text("SELECT verification_status FROM vendor_profiles WHERE org_id = :o FOR UPDATE"),
        {"o": vendor_org_id},
    )
    if current is None:
        raise NotAvailable()
    if current not in allowed_from:
        raise Conflict(f"cannot {action} a vendor that is {current}")
    if action == "approve":
        missing = compliance.missing_for_approval(db, vendor_org_id)
        if missing:
            raise Conflict(
                "accept these documents first: " + ", ".join(m.replace("_", " ") for m in missing)
            )
    db.execute(
        text(
            "UPDATE vendor_profiles SET verification_status = :s, verification_reason = :r,"
            " verified_at = CASE WHEN :ap THEN now() ELSE verified_at END,"
            " verified_by = CASE WHEN :ap THEN CAST(:a AS uuid) ELSE verified_by END,"
            " updated_at = now() WHERE org_id = :o"
        ),
        {"s": to, "ap": to == "approved", "r": reason, "a": actor.user_id, "o": vendor_org_id},
    )
    db.execute(
        text(
            "INSERT INTO vendor_verification_history"
            " (org_id, from_status, to_status, reason, actor_user_id)"
            " VALUES (:o, :f, :t, :r, :a)"
        ),
        {"o": vendor_org_id, "f": current, "t": to, "r": reason, "a": actor.user_id},
    )
    # The vendor organisation becomes active the first time it is verified.
    if to == "approved" and get_status(db, vendor_org_id) is OrgStatus.PENDING_ACTIVATION:
        activate(
            db,
            org_id=vendor_org_id,
            actor=actor.user_id,
            actor_org=actor.org_id,
            reason="vendor verified",
        )
    record(
        db,
        org_id=vendor_org_id,
        action=f"vendors.verification_{to}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor",
        subject_id=str(vendor_org_id),
        data={"from": current, "to": to, "reason": reason},
    )
    return to


# -- buyer: directory and relationships ---------------------------------------------------

REL_COLUMNS = (
    "r.id, r.vendor_org_id, r.status, r.initiated_by, r.vendor_code, r.categories,"
    " r.payment_terms, r.status_reason, r.approved_at, r.created_at, r.updated_at,"
    " p.display_name AS vendor_name, p.gstin, p.city, p.state, p.vendor_kind, p.vendor_type,"
    " p.product_categories, p.service_categories, p.verification_status,"
    " (r.status = 'approved' AND p.verification_status = 'approved') AS eligible"
)
REL_FROM = " FROM buyer_vendor_relationships r JOIN vendor_profiles p ON p.org_id = r.vendor_org_id"


def directory(
    db: Session,
    *,
    search: str | None,
    gstin: str | None,
    vendor_org_id: uuid.UUID | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    if search is not None:
        search = search.strip().lower() or None
    if gstin is not None:
        gstin = gstin.strip().upper() or None
    rows = db.execute(
        text("SELECT * FROM vendors_directory(:q, :g, :v, :l)"),
        {"q": search, "g": gstin, "v": vendor_org_id, "l": limit},
    ).mappings()
    return [dict(r) for r in rows]


def list_relationships(db: Session, status: str | None) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"SELECT {REL_COLUMNS}{REL_FROM}"
            " WHERE CAST(:s AS text) IS NULL OR r.status = :s ORDER BY p.display_name"
        ),
        {"s": status},
    ).mappings()
    return [dict(r) for r in rows]


def summary(db: Session) -> dict[str, int]:
    """Counts for the Vendor Management screen (screen 06), over this buyer's relationships."""
    row = (
        db.execute(
            text(
                "SELECT count(*) AS registered,"
                " count(*) FILTER (WHERE r.status = 'approved'"
                "   AND p.verification_status = 'approved') AS approved_eligible,"
                " count(*) FILTER (WHERE p.verification_status = 'pending_verification')"
                "   AS pending_verification,"
                " count(*) FILTER (WHERE r.status IN ('pending_approval', 'info_requested'))"
                "   AS pending_approval,"
                " count(*) FILTER (WHERE r.status = 'invited') AS invited,"
                " count(*) FILTER (WHERE r.status = 'suspended'"
                "   OR p.verification_status IN ('suspended', 'blacklisted'))"
                "   AS suspended_or_blacklisted"
                f"{REL_FROM}"
            )
        )
        .mappings()
        .one()
    )
    return {k: int(v) for k, v in row.items()}


def get_relationship(db: Session, relationship_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                f"SELECT {REL_COLUMNS}, p.pan, p.contact_name, p.contact_email,"
                f" p.contact_phone, p.address, p.payment_terms AS vendor_payment_terms,"
                f" p.certificates{REL_FROM} WHERE r.id = :id"
            ),
            {"id": relationship_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotAvailable()
    history = db.execute(
        text(
            "SELECT from_status, to_status, reason, actor_user_id, actor_org_id, created_at"
            " FROM vendor_relationship_history WHERE relationship_id = :id ORDER BY id"
        ),
        {"id": relationship_id},
    ).mappings()
    return {**dict(row), "history": [dict(h) for h in history]}


def _history(
    db: Session,
    actor: Principal,
    *,
    relationship_id: uuid.UUID,
    vendor_org_id: uuid.UUID,
    before: str | None,
    after: str,
    reason: str | None,
) -> None:
    db.execute(
        text(
            "INSERT INTO vendor_relationship_history (org_id, relationship_id, vendor_org_id,"
            " from_status, to_status, reason, actor_user_id, actor_org_id)"
            " VALUES (:o, :r, :v, :f, :t, :reason, :u, :o)"
        ),
        {
            "o": actor.org_id,
            "r": relationship_id,
            "v": vendor_org_id,
            "f": before,
            "t": after,
            "reason": reason,
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"vendors.relationship_{after}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_relationship",
        subject_id=str(relationship_id),
        data={"vendor_org_id": str(vendor_org_id), "from": before, "to": after, "reason": reason},
    )
    publish(
        db,
        org_id=actor.org_id,
        module="vendors",
        event_type="vendors.relationship_status_changed",
        version=1,
        payload={
            "relationship_id": str(relationship_id),
            "vendor_org_id": str(vendor_org_id),
            "from": before,
            "to": after,
        },
    )


def _find_vendor(db: Session, vendor_org_id: uuid.UUID | None, gstin: str | None) -> uuid.UUID:
    """A vendor the buyer may invite: already related to this buyer, or findable in the
    directory by GSTIN or id (pending or verified; never suspended or blacklisted)."""
    if vendor_org_id is None and not gstin:
        raise Conflict("give a vendor id or a GSTIN")
    if vendor_org_id is not None and not gstin:
        related = db.scalar(
            text("SELECT org_id FROM vendor_profiles WHERE org_id = :o"), {"o": vendor_org_id}
        )
        if related is not None:
            return vendor_org_id
    cards = directory(db, search=None, gstin=gstin, vendor_org_id=vendor_org_id, limit=1)
    if not cards:
        raise NotAvailable()
    found: uuid.UUID = cards[0]["vendor_org_id"]
    return found


def invite(
    db: Session,
    actor: Principal,
    *,
    vendor_org_id: uuid.UUID | None,
    gstin: str | None,
    categories: list[str],
    vendor_code: str | None,
    payment_terms: str | None,
) -> uuid.UUID:
    """Invite a vendor (found by GSTIN or from the directory). Re-inviting a rejected or
    inactive relationship reopens it; anything else already open is a conflict."""
    vendor = _find_vendor(db, vendor_org_id, gstin)
    cats = normalise_categories(categories)
    existing = db.execute(
        text(
            "SELECT id, status FROM buyer_vendor_relationships WHERE vendor_org_id = :v FOR UPDATE"
        ),
        {"v": vendor},
    ).first()
    try:
        with db.begin_nested():
            if existing is None:
                rel_id = uuid.uuid4()
                db.execute(
                    text(
                        "INSERT INTO buyer_vendor_relationships (id, org_id, vendor_org_id,"
                        " buyer_name, status, initiated_by, vendor_code, categories,"
                        " payment_terms, created_by) VALUES (:id, :o, :v, :bn, 'invited',"
                        " 'buyer', :code, :cats, :terms, :u)"
                    ),
                    {
                        "id": rel_id,
                        "o": actor.org_id,
                        "v": vendor,
                        "bn": get_name(db, actor.org_id) or "",
                        "code": vendor_code,
                        "cats": cats,
                        "terms": payment_terms,
                        "u": actor.user_id,
                    },
                )
                before = None
            elif existing.status in ("rejected", "inactive"):
                rel_id = existing.id
                before = existing.status
                db.execute(
                    text(
                        "UPDATE buyer_vendor_relationships SET status = 'invited',"
                        " initiated_by = 'buyer', vendor_code = coalesce(:code, vendor_code),"
                        " categories = :cats, payment_terms = coalesce(:terms, payment_terms),"
                        " status_reason = NULL, approved_by = NULL, approved_at = NULL,"
                        " updated_at = now() WHERE id = :id"
                    ),
                    {"id": rel_id, "code": vendor_code, "cats": cats, "terms": payment_terms},
                )
            else:
                raise Conflict(
                    f"a relationship with this vendor already exists ({existing.status})"
                )
    except IntegrityError as exc:
        if "code" in _constraint(exc):
            raise Conflict("this vendor code is already used for another vendor") from exc
        raise
    _history(
        db,
        actor,
        relationship_id=rel_id,
        vendor_org_id=vendor,
        before=before,
        after="invited",
        reason=None,
    )
    return rel_id


def update_relationship(
    db: Session, actor: Principal, relationship_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    allowed = {"vendor_code", "categories", "payment_terms"}
    unknown = set(changes) - allowed
    if unknown:
        raise Conflict(f"fields not editable: {sorted(unknown)}")
    if "categories" in changes:
        changes["categories"] = normalise_categories(changes["categories"] or [])
    get_relationship(db, relationship_id)  # 404 if not this buyer's
    if changes:
        sets = ", ".join(f"{k} = :{k}" for k in changes)
        try:
            with db.begin_nested():
                db.execute(
                    text(
                        f"UPDATE buyer_vendor_relationships SET {sets}, updated_at = now()"  # noqa: S608
                        " WHERE id = :id"
                    ),
                    {**changes, "id": relationship_id},
                )
        except IntegrityError as exc:
            if "code" in _constraint(exc):
                raise Conflict("this vendor code is already used for another vendor") from exc
            raise
        record(
            db,
            org_id=actor.org_id,
            action="vendors.relationship_updated",
            actor_user_id=actor.user_id,
            actor_org_id=actor.org_id,
            subject_type="vendor_relationship",
            subject_id=str(relationship_id),
            data={"fields": sorted(changes)},
        )
    return get_relationship(db, relationship_id)


LAYER_B = {
    "approve": ({"pending_approval", "info_requested"}, "approved"),
    "reject": ({"pending_approval", "info_requested"}, "rejected"),
    "request_info": ({"pending_approval"}, "info_requested"),
    "suspend": ({"approved"}, "suspended"),
    "reinstate": ({"suspended"}, "approved"),
    "deactivate": (
        {"invited", "pending_approval", "info_requested", "approved", "suspended"},
        "inactive",
    ),
}


def decide(
    db: Session, actor: Principal, *, relationship_id: uuid.UUID, action: str, reason: str | None
) -> str:
    allowed_from, to = LAYER_B[action]
    if action in REASON_REQUIRED and not (reason and reason.strip()):
        raise Conflict("a reason is required")
    row = db.execute(
        text(
            "SELECT r.status, r.vendor_org_id, p.verification_status"
            f"{REL_FROM} WHERE r.id = :id FOR UPDATE OF r"
        ),
        {"id": relationship_id},
    ).first()
    if row is None:
        raise NotAvailable()
    if row.status not in allowed_from:
        raise Conflict(f"cannot {action.replace('_', ' ')} a relationship that is {row.status}")
    if to == "approved" and row.verification_status != "approved":
        raise Conflict(
            "this vendor is not verified by GoXL yet "
            f"(platform status: {row.verification_status}); it cannot be approved"
        )
    db.execute(
        text(
            "UPDATE buyer_vendor_relationships SET status = :s, status_reason = :r,"
            " approved_by = CASE WHEN :ap THEN CAST(:u AS uuid) ELSE approved_by END,"
            " approved_at = CASE WHEN :ap THEN now() ELSE approved_at END,"
            " updated_at = now() WHERE id = :id"
        ),
        {"s": to, "ap": to == "approved", "r": reason, "u": actor.user_id, "id": relationship_id},
    )
    _history(
        db,
        actor,
        relationship_id=relationship_id,
        vendor_org_id=row.vendor_org_id,
        before=row.status,
        after=to,
        reason=reason,
    )
    return to
