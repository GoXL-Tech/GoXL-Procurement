"""Vendor registration and each company's two-step vendor approval (ADR-0016).

Each buyer company checks and approves its own vendors; GoXL does not (founder decision
25 Nov 2026). Every status change is written to an append-only history table and to the
audit log. Relationship status rules (anything not listed is refused with 409):

    (none) | rejected | inactive -> invited        company invites            (vendors.manage)
    invited -> pending_check | inactive            vendor accepts / declines
    info_requested -> pending_check                vendor answers (checked again)

    Step 1 - check (vendors.relationship.check)
    pending_check -> pending_approval              documents accepted: "mark checked"
    pending_check -> info_requested | rejected

    Step 2 - final approval (vendors.relationship.approve, Super Admin by default)
    pending_approval -> approved | info_requested | rejected
    approved -> suspended, suspended -> approved
    any open status -> inactive

Marking a vendor checked needs this company's own acceptance of the vendor's current GST
certificate and PAN card (D14). A vendor is usable for procurement only when approved.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.db import set_tenant_context, tenant_session
from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.principal import OrgKind, Principal
from app.modules.vendors import compliance, tax_check
from app.platform.access.public import SUPER_ADMIN, assign_vendor_registrant, user_roles
from app.platform.audit.public import record
from app.platform.identity.public import (
    consume_signup_ticket,
    create_invited_user,
    create_user,
    issue_password_setup,
)
from app.platform.organisations.public import (
    CompanyProfile,
    create_registered_organisation,
    find_buyer_by_gstin,
    get_name,
)

VENDOR_KINDS = ("material_supplier", "service_provider", "contractor", "both")
VENDOR_TYPES = ("manufacturer", "trader", "stockist", "fabricator", "distributor")
# How the vendor delivers (reference prototype vendor detail), code -> name.
DELIVERY_MODES: dict[str, str] = {
    "own_fleet": "Own fleet",
    "logistics_partners": "Third-party logistics partners",
    "ex_works": "Ex-works / buyer arranges transport",
    "own_fleet_and_rail": "Own fleet + rail siding",
}
# Operating areas: India's 28 states and 8 union territories (same list as ven_0008).
OPERATING_STATES = (
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa",
    "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala",
    "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland",
    "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "West Bengal", "Andaman & Nicobar Islands",
    "Chandigarh", "Dadra & Nagar Haveli and Daman & Diu", "Delhi", "Jammu & Kashmir",
    "Ladakh", "Lakshadweep", "Puducherry",
)  # fmt: skip
MAX_EXPERIENCE_CHARS = 2000


class TicketInvalid(Exception):
    pass


class Duplicate(Exception):
    pass


class InvalidVendorData(ValueError):
    pass


# -- shared helpers -----------------------------------------------------------------------

# The fixed categories of the reference "Register new vendor" form (JM p.14), as
# code -> name: 15 product categories and 12 service / work categories.
PRODUCT_CATEGORIES: dict[str, str] = {
    "structural_steel": "Structural Steel",
    "reinforcement_steel": "Reinforcement Steel",
    "cement": "Cement",
    "cables_conductors": "Cables & Conductors",
    "aluminium_copper": "Aluminium & Copper",
    "piping_fittings": "Piping & Fittings",
    "valves": "Valves",
    "pumps": "Pumps",
    "transformers_switchgear": "Transformers & Switchgear",
    "motors_drives": "Motors & Drives",
    "bearings_power_transmission": "Bearings & Power Transmission",
    "hydraulics_pneumatics": "Hydraulics & Pneumatics",
    "automation_controls": "Automation & Controls",
    "tools_consumables": "Tools & Consumables",
    "fuel_lubricants": "Fuel & Lubricants",
}
SERVICE_CATEGORIES: dict[str, str] = {
    "civil_structural_works": "Civil & Structural Works",
    "erection_fabrication": "Erection & Fabrication",
    "electrical_works": "Electrical Works",
    "piping_mechanical_works": "Piping & Mechanical Works",
    "painting_insulation": "Painting & Insulation",
    "scaffolding_shuttering": "Scaffolding & Shuttering",
    "equipment_hire": "Equipment Hire",
    "transport_logistics": "Transport & Logistics",
    "inspection_testing": "Inspection & Testing",
    "maintenance_amc": "Maintenance / AMC",
    "manpower_supply": "Manpower Supply",
    "consultancy": "Consultancy",
}


def _lookup(table: dict[str, str]) -> dict[str, str]:
    return {
        **{code: code for code in table},
        **{" ".join(name.lower().split()): code for code, name in table.items()},
    }


_PRODUCT_LOOKUP = _lookup(PRODUCT_CATEGORIES)
_SERVICE_LOOKUP = _lookup(SERVICE_CATEGORIES)
_ANY_LOOKUP = {**_PRODUCT_LOOKUP, **_SERVICE_LOOKUP}


def _key(value: str) -> str:
    return " ".join(value.lower().split())


def _state_key(value: str) -> str:
    return _key(value.replace("&", " and "))


_STATE_LOOKUP = {_state_key(s): s for s in OPERATING_STATES}


def operating_state(value: str) -> str | None:
    """The state's standard name for any spelling case ("tamil nadu", "Jammu and
    Kashmir"), else None."""
    return _STATE_LOOKUP.get(_state_key(value))


def normalise_operating_states(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    for raw in values:
        if not raw.strip():
            continue
        name = operating_state(raw)
        if name is None:
            raise InvalidVendorData(f"unknown state or union territory: {raw.strip()!r}")
        if name not in out:
            out.append(name)
    return out


def _check_extras(values: dict[str, Any]) -> dict[str, Any]:
    """Validate and clean the profile extras present in `values` (operating states, past
    experience, delivery mode); returns only those keys."""
    out: dict[str, Any] = {}
    if "operating_states" in values:
        out["operating_states"] = normalise_operating_states(values["operating_states"] or [])
    if "past_experience" in values:
        text_ = (values["past_experience"] or "").strip() or None
        if text_ is not None and len(text_) > MAX_EXPERIENCE_CHARS:
            raise InvalidVendorData(
                f"past experience is limited to {MAX_EXPERIENCE_CHARS} characters"
            )
        out["past_experience"] = text_
    if "delivery_mode" in values:
        mode = values["delivery_mode"]
        if mode is not None and mode not in DELIVERY_MODES:
            raise InvalidVendorData(f"delivery mode must be one of {', '.join(DELIVERY_MODES)}")
        out["delivery_mode"] = mode
    return out


def product_category(value: str) -> str | None:
    """The product category code for a code or a name (any case), else None."""
    return _PRODUCT_LOOKUP.get(_key(value))


def any_category(value: str) -> str | None:
    """The product or service category code for a code or a name, else None."""
    return _ANY_LOOKUP.get(_key(value))


def _normalise(
    values: Iterable[str], lookup: dict[str, str], names: Iterable[str], kind: str
) -> list[str]:
    out: list[str] = []
    for raw in values:
        if not raw.strip():
            continue
        code = lookup.get(_key(raw))
        if code is None:
            raise InvalidVendorData(
                f"unknown {kind} category {raw!r}; choose from: " + ", ".join(names)
            )
        if code not in out:
            out.append(code)
    return out


def normalise_product_categories(values: Iterable[str]) -> list[str]:
    return _normalise(values, _PRODUCT_LOOKUP, PRODUCT_CATEGORIES.values(), "product")


def normalise_service_categories(values: Iterable[str]) -> list[str]:
    return _normalise(values, _SERVICE_LOOKUP, SERVICE_CATEGORIES.values(), "service")


def normalise_any_categories(values: Iterable[str]) -> list[str]:
    """A company's own categories for a vendor: any product or service category."""
    names = [*PRODUCT_CATEGORIES.values(), *SERVICE_CATEGORIES.values()]
    return _normalise(values, _ANY_LOOKUP, names, "product or service")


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
    operating_states: list[str] = field(default_factory=list)
    past_experience: str | None = None
    delivery_mode: str | None = None


@dataclass(frozen=True)
class Registered:
    org_id: uuid.UUID
    user_id: uuid.UUID


def _check_details(d: VendorDetails) -> tuple[list[str], list[str], dict[str, Any]]:
    try:
        tax_check.check_at_entry(d.gstin, d.pan)  # GSTIN check digit, state, PAN type
    except tax_check.InvalidTaxIdentity as exc:
        raise InvalidVendorData(str(exc)) from exc
    if d.vendor_kind not in VENDOR_KINDS:
        raise InvalidVendorData(f"vendor kind must be one of {', '.join(VENDOR_KINDS)}")
    if d.vendor_type is not None and d.vendor_type not in VENDOR_TYPES:
        raise InvalidVendorData(f"vendor type must be one of {', '.join(VENDOR_TYPES)}")
    products = normalise_product_categories(d.product_categories)
    services = normalise_service_categories(d.service_categories)
    if not products and not services:
        raise InvalidVendorData("choose at least one product or service category")  # BR-101
    extras = _check_extras(
        {
            "operating_states": d.operating_states,
            "past_experience": d.past_experience,
            "delivery_mode": d.delivery_mode,
        }
    )
    return products, services, extras


def _insert_profile(
    db: Session,
    org_id: uuid.UUID,
    details: VendorDetails,
    products: list[str],
    services: list[str],
    extras: dict[str, Any],
    *,
    claimed: bool,
    registered_by_org: uuid.UUID | None = None,
    claim_user_id: uuid.UUID | None = None,
) -> None:
    """Insert the vendor profile. Must run in the vendor organisation's own context."""
    db.execute(
        text(
            "INSERT INTO vendor_profiles (org_id, display_name, gstin, pan, contact_name,"
            " contact_email, contact_phone, address, city, state, vendor_kind, vendor_type,"
            " product_categories, service_categories, payment_terms, certificates,"
            " operating_states, past_experience, delivery_mode,"
            " claimed_at, registered_by_org, claim_user_id) VALUES (:o, :n, :g, :p, :cn, :ce,"
            " :cp, :addr, :city, :state, :kind, :type, :prod, :serv, :terms, :certs,"
            " :areas, :exp, :dm, CASE WHEN :claimed THEN now() END, :rb, :cu)"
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
            "areas": extras["operating_states"],
            "exp": extras["past_experience"],
            "dm": extras["delivery_mode"],
            "claimed": claimed,
            "rb": registered_by_org,
            "cu": claim_user_id,
        },
    )


def register_vendor(
    *, ticket: str, full_name: str, password: str, details: VendorDetails
) -> Registered:
    """One transaction: consume the signup ticket, create the vendor organisation, its
    profile and the registering user with the Vendor role. Any failure rolls everything
    back, including the ticket, so the vendor can correct the form and retry."""
    products, services, extras = _check_details(details)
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
            _insert_profile(db, org_id, details, products, services, extras, claimed=True)
            tax_check.run_check(
                db, vendor_org_id=org_id, requested_by_org=org_id, requested_by_user=user_id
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
    " payment_terms, certificates, operating_states, past_experience, delivery_mode,"
    " claimed_at, created_at, updated_at"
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
    "operating_states",
    "past_experience",
    "delivery_mode",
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


def mark_claimed(db: Session, principal: Principal) -> None:
    """A vendor added by a company is claimed the first time its user signs in and uses
    the vendor side. No-op for every later request."""
    db.execute(
        text(
            "UPDATE vendor_profiles SET claimed_at = now() WHERE org_id = :o AND claimed_at IS NULL"
        ),
        {"o": principal.org_id},
    )


def update_own_profile(
    db: Session, principal: Principal, changes: dict[str, Any]
) -> dict[str, Any]:
    """Contact, address, kind, type, categories, terms, certificates, operating areas,
    past experience and delivery mode. Legal name,
    GSTIN and PAN are not editable here (D15: a change must be checked again by every
    company, which needs its own flow)."""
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
    if "product_categories" in changes:
        changes["product_categories"] = normalise_product_categories(
            changes["product_categories"] or []
        )
    if "service_categories" in changes:
        changes["service_categories"] = normalise_service_categories(
            changes["service_categories"] or []
        )
    if "certificates" in changes:
        changes["certificates"] = [c.strip() for c in changes["certificates"] or [] if c.strip()]
    changes.update(_check_extras(changes))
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


# Relationship states in which the company is checking or working with the vendor.
ENGAGED = ("pending_check", "pending_approval", "info_requested", "approved", "suspended")
REASON_REQUIRED = {
    "reject",
    "request_info",
    "suspend",
    "deactivate",
    "blacklist",
    "decline_application",
    "remove_blacklist",
}


# -- vendor: apply to a company ---------------------------------------------------------


def apply_to_company(
    db: Session, principal: Principal, *, gstin: str, note: str | None
) -> dict[str, Any]:
    """The vendor asks to work with a company it knows, found by the company's GSTIN (no
    browsing of companies). The company accepts or declines; if accepted, it checks and
    approves the vendor in the usual two steps."""
    found = find_buyer_by_gstin(db, gstin.strip().upper())
    if found is None:
        raise NotAvailable()
    buyer_org, buyer_name = found
    try:
        with db.begin_nested():
            row = db.execute(
                text("SELECT relationship_id, from_status FROM vendors_apply(:b, :n, :note, :u)"),
                {"b": buyer_org, "n": buyer_name, "note": note, "u": principal.user_id},
            ).one()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "P0002":
            raise NotAvailable() from exc
        raise Conflict(_db_message(exc, "application refused")) from exc
    record(
        db,
        org_id=principal.org_id,
        action="vendors.applied_to_company",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="vendor_relationship",
        subject_id=str(row.relationship_id),
        data={"buyer_org_id": str(buyer_org), "from": row.from_status},
    )
    return next(r for r in own_relationships(db, principal) if r["id"] == row.relationship_id)


# -- buyer: directory and relationships ---------------------------------------------------

REL_COLUMNS = (
    "r.id, r.vendor_org_id, r.status, r.initiated_by, r.vendor_code, r.categories,"
    " r.payment_terms, r.status_reason, r.approved_at, r.created_at, r.updated_at,"
    " p.display_name AS vendor_name, p.gstin, p.city, p.state, p.vendor_kind, p.vendor_type,"
    " p.product_categories, p.service_categories, r.checked_at, r.check_note,"
    " p.operating_states, p.delivery_mode,"
    " coalesce(r.vendor_since, CAST(extract(year FROM r.approved_at) AS smallint))"
    " AS vendor_since,"
    " p.claimed_at IS NOT NULL AS claimed, (r.status = 'approved') AS eligible"
)
# Reference columns (JM p.13) that need purchase orders and deliveries, which are not
# built yet: returned as null, never as zero.
PERFORMANCE_COLUMNS = ("performance_score", "on_time_pct", "orders")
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
        search = search.strip()
        search = any_category(search) or search.lower() or None
    if gstin is not None:
        gstin = gstin.strip().upper() or None
    rows = db.execute(
        text("SELECT * FROM vendors_directory(:q, :g, :v, :l)"),
        {"q": search, "g": gstin, "v": vendor_org_id, "l": limit},
    ).mappings()
    return [dict(r) for r in rows]


def list_relationships(
    db: Session,
    *,
    status: str | None = None,
    kind: str | None = None,
    category: str | None = None,
    state: str | None = None,
    search: str | None = None,
    serves_state: str | None = None,
) -> list[dict[str, Any]]:
    """The Vendor Management table (JM p.13): this company's vendors, filtered by status,
    kind, category, state (where the vendor is based), serves_state (based there or lists
    it as an operating area) and a search over name, city, GSTIN and vendor code."""
    if serves_state is not None:
        serves_state = operating_state(serves_state) or serves_state.strip()
    if category is not None:
        category = any_category(category) or _key(category)
    q = f"%{search.strip()}%" if search and search.strip() else None
    rows = db.execute(
        text(
            f"SELECT {REL_COLUMNS}{REL_FROM}"
            " WHERE (CAST(:s AS text) IS NULL OR r.status = :s)"
            " AND (CAST(:k AS text) IS NULL OR p.vendor_kind = :k"
            "      OR (p.vendor_kind = 'both'"
            "          AND :k IN ('material_supplier', 'service_provider')))"
            " AND (CAST(:c AS text) IS NULL OR :c = ANY (p.product_categories)"
            "      OR :c = ANY (p.service_categories) OR :c = ANY (r.categories))"
            " AND (CAST(:st AS text) IS NULL OR lower(p.state) = lower(:st))"
            " AND (CAST(:ss AS text) IS NULL OR lower(p.state) = lower(:ss)"
            "      OR :ss = ANY (p.operating_states))"
            " AND (CAST(:q AS text) IS NULL OR p.display_name ILIKE :q OR p.city ILIKE :q"
            "      OR p.gstin ILIKE :q OR r.vendor_code ILIKE :q)"
            " ORDER BY p.display_name"
        ),
        {"s": status, "k": kind, "c": category, "st": state, "q": q, "ss": serves_state},
    ).mappings()
    return [{**dict(r), **dict.fromkeys(PERFORMANCE_COLUMNS)} for r in rows]


def summary(db: Session) -> dict[str, int]:
    """Counts for the Vendor Management screen (JM p.13), over this company's vendors:
    the four reference boxes first, then the detail behind them."""
    row = (
        db.execute(
            text(
                "SELECT count(*) AS registered,"
                " count(*) FILTER (WHERE status = 'approved') AS approved_eligible,"
                " count(*) FILTER (WHERE status IN ('pending_check', 'pending_approval',"
                "   'info_requested')) AS pending_verification,"
                " count(*) FILTER (WHERE status IN ('suspended', 'blacklisted'))"
                "   AS suspended_or_blacklisted,"
                " count(*) FILTER (WHERE status = 'pending_check') AS pending_check,"
                " count(*) FILTER (WHERE status = 'pending_approval') AS pending_approval,"
                " count(*) FILTER (WHERE status = 'info_requested') AS info_requested,"
                " count(*) FILTER (WHERE status = 'invited') AS invited,"
                " count(*) FILTER (WHERE status = 'applied') AS applications,"
                " count(*) FILTER (WHERE status = 'suspended') AS suspended,"
                " count(*) FILTER (WHERE status = 'blacklisted') AS blacklisted"
                " FROM buyer_vendor_relationships"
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
                f" p.certificates, p.past_experience, r.vendor_since AS vendor_since_set"
                f"{REL_FROM} WHERE r.id = :id"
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
    return {
        **dict(row),
        "history": [dict(h) for h in history],
        "tax_check": tax_check.latest(db, row["vendor_org_id"]),
    }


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
        data={
            "ref": db.scalar(
                text("SELECT display_name FROM vendor_profiles WHERE org_id = :v"),
                {"v": vendor_org_id},
            ),
            "vendor_org_id": str(vendor_org_id),
            "from": before,
            "to": after,
            "reason": reason,
        },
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
    """A vendor the company may invite: already related to it, or found in the directory
    by GSTIN or id."""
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
    cats = normalise_any_categories(categories)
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
            elif existing.status == "blacklisted":
                raise Conflict("your company has blacklisted this vendor; it cannot be invited")
            elif existing.status in ("rejected", "inactive"):
                rel_id = existing.id
                before = existing.status
                db.execute(
                    text(
                        "UPDATE buyer_vendor_relationships SET status = 'invited',"
                        " initiated_by = 'buyer', vendor_code = coalesce(:code, vendor_code),"
                        " categories = :cats, payment_terms = coalesce(:terms, payment_terms),"
                        " status_reason = NULL, approved_by = NULL, approved_at = NULL,"
                        " checked_by = NULL, checked_at = NULL, check_note = NULL,"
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


# -- a company adds a vendor that has not signed up yet ----------------------------------

CLAIM_LINK_TTL_MINUTES = 7 * 24 * 60  # the emailed claim link works for seven days


@dataclass(frozen=True)
class AddedVendor:
    relationship_id: uuid.UUID
    vendor_org_id: uuid.UUID
    already_registered: bool
    claim_email: str | None = None
    claim_token: str | None = None  # delivered by email only; never returned to the company


def _as_vendor(db: Session, vendor_org_id: uuid.UUID) -> None:
    set_tenant_context(db, org_id=vendor_org_id, org_kind=OrgKind.VENDOR, user_id=None)


def _back_to_company(db: Session, actor: Principal) -> None:
    set_tenant_context(db, org_id=actor.org_id, org_kind=OrgKind.BUYER, user_id=actor.user_id)


def add_vendor_for_company(
    db: Session,
    actor: Principal,
    details: VendorDetails,
    *,
    categories: list[str],
    vendor_code: str | None,
) -> AddedVendor:
    """The company fills in the vendor form (JM p.13 "Register vendor"). A vendor already on
    the system (same GSTIN) is simply invited. Otherwise an unclaimed vendor account is
    created with the contact email as its user, the company's invitation is attached, and a
    claim link is issued for the vendor to set its password. The vendor still accepts the
    invitation itself, and the company still checks and approves it in two steps."""
    products, services, extras = _check_details(details)
    if not details.contact_email:
        raise InvalidVendorData("give the vendor's contact email; the claim link is sent there")
    existing = directory(db, search=None, gstin=details.gstin, limit=1)
    if existing:
        rel_id = invite(
            db,
            actor,
            vendor_org_id=existing[0]["vendor_org_id"],
            gstin=None,
            categories=categories,
            vendor_code=vendor_code,
            payment_terms=details.payment_terms,
        )
        return AddedVendor(rel_id, existing[0]["vendor_org_id"], already_registered=True)
    try:
        with db.begin_nested():
            vendor_org = create_registered_organisation(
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
            )  # now in the new vendor's context
            user_id = create_invited_user(
                db,
                org_id=vendor_org,
                full_name=details.contact_name or details.legal_name,
                email=details.contact_email,
            )
            assign_vendor_registrant(db, org_id=vendor_org, user_id=user_id)
            _insert_profile(
                db,
                vendor_org,
                details,
                products,
                services,
                extras,
                claimed=False,
                registered_by_org=actor.org_id,
                claim_user_id=user_id,
            )
            tax_check.run_check(
                db, vendor_org_id=vendor_org, requested_by_org=vendor_org, requested_by_user=None
            )
            token = issue_password_setup(
                db, user_id=user_id, org_id=vendor_org, ttl_minutes=CLAIM_LINK_TTL_MINUTES
            )
            record(
                db,
                org_id=vendor_org,
                action="vendors.added_by_company",
                actor_user_id=actor.user_id,
                actor_org_id=actor.org_id,
                subject_type="vendor",
                subject_id=str(vendor_org),
                data={"company_org_id": str(actor.org_id)},
            )
            _back_to_company(db, actor)
    except IntegrityError as exc:
        _back_to_company(db, actor)
        constraint = _constraint(exc)
        if "gstin" in constraint:
            raise Duplicate("a vendor with this GSTIN is already registered") from exc
        if "email" in constraint or "phone" in constraint:
            raise Duplicate("an account with this email or phone already exists") from exc
        raise
    rel_id = invite(
        db,
        actor,
        vendor_org_id=vendor_org,
        gstin=None,
        categories=categories,
        vendor_code=vendor_code,
        payment_terms=details.payment_terms,
    )
    record(
        db,
        org_id=actor.org_id,
        action="vendors.vendor_added",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_relationship",
        subject_id=str(rel_id),
        data={"vendor_org_id": str(vendor_org)},
    )
    return AddedVendor(
        rel_id,
        vendor_org,
        already_registered=False,
        claim_email=details.contact_email,
        claim_token=token,
    )


def resend_claim(db: Session, actor: Principal, relationship_id: uuid.UUID) -> tuple[str, str]:
    """A new claim link for a vendor this company added that has not claimed its account
    yet. Earlier links stay valid until they expire. Returns (email, token)."""
    row = db.execute(
        text(
            "SELECT r.vendor_org_id, p.claimed_at, p.registered_by_org, p.claim_user_id,"
            " p.contact_email FROM buyer_vendor_relationships r"
            " JOIN vendor_profiles p ON p.org_id = r.vendor_org_id WHERE r.id = :id"
        ),
        {"id": relationship_id},
    ).first()
    if row is None:
        raise NotAvailable()
    if row.registered_by_org != actor.org_id or row.claim_user_id is None:
        raise Conflict("only the company that added this vendor can resend its claim link")
    if row.claimed_at is not None:
        raise Conflict("the vendor has already claimed its account")
    _as_vendor(db, row.vendor_org_id)
    try:
        token = issue_password_setup(
            db,
            user_id=row.claim_user_id,
            org_id=row.vendor_org_id,
            ttl_minutes=CLAIM_LINK_TTL_MINUTES,
        )
    finally:
        _back_to_company(db, actor)
    record(
        db,
        org_id=actor.org_id,
        action="vendors.claim_link_resent",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_relationship",
        subject_id=str(relationship_id),
    )
    return str(row.contact_email), token


def update_relationship(
    db: Session, actor: Principal, relationship_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    allowed = {"vendor_code", "categories", "payment_terms", "vendor_since"}
    unknown = set(changes) - allowed
    if unknown:
        raise Conflict(f"fields not editable: {sorted(unknown)}")
    since = changes.get("vendor_since")
    if since is not None and not 1950 <= since <= datetime.now(UTC).year:
        raise InvalidVendorData("vendor since must be a year from 1950 to this year")
    if "categories" in changes:
        changes["categories"] = normalise_any_categories(changes["categories"] or [])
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


CHECK_ACTIONS = {
    "mark_checked": ({"pending_check"}, "pending_approval"),
    "request_info": ({"pending_check"}, "info_requested"),
    "reject": ({"pending_check"}, "rejected"),
}
# A vendor's application (it applied by itself): the company accepts it into the usual
# two steps, or declines it (vendors.manage, like inviting).
APPLICATION_ACTIONS = {
    "accept_application": ({"applied"}, "pending_check"),
    "decline_application": ({"applied"}, "rejected"),
}
APPROVE_ACTIONS = {
    "approve": ({"pending_approval"}, "approved"),
    "request_info": ({"pending_approval"}, "info_requested"),
    "reject": ({"pending_check", "pending_approval", "info_requested"}, "rejected"),
    "suspend": ({"approved"}, "suspended"),
    "reinstate": ({"suspended"}, "approved"),
    "deactivate": (
        {"invited", "pending_check", "pending_approval", "info_requested", "approved", "suspended"},
        "inactive",
    ),
    # A blacklisted vendor cannot be reinstated or invited again; only the Super Admin
    # can take it off the blacklist, with a justification (founder, V13): it becomes
    # inactive, and the company invites it again and checks and approves it afresh.
    "remove_blacklist": ({"blacklisted"}, "inactive"),
    "blacklist": (
        {
            "invited",
            "applied",
            "pending_check",
            "pending_approval",
            "info_requested",
            "approved",
            "suspended",
            "rejected",
            "inactive",
        },
        "blacklisted",
    ),
}


def decide(
    db: Session,
    actor: Principal,
    *,
    relationship_id: uuid.UUID,
    action: str,
    reason: str | None,
    step: str,
) -> str:
    """step "check" (step 1) or "approve" (step 2); the route has checked the permission."""
    table = {"check": CHECK_ACTIONS, "application": APPLICATION_ACTIONS}.get(step, APPROVE_ACTIONS)
    allowed_from, to = table[action]
    if action in REASON_REQUIRED and not (reason and reason.strip()):
        raise Conflict("a reason is required")
    if action == "remove_blacklist":
        if SUPER_ADMIN not in user_roles(db, actor.user_id):
            raise Forbidden("only the Super Admin can take a vendor off the blacklist")
        if len((reason or "").strip()) < 10:
            raise Conflict("give a justification (at least 10 characters)")
    row = db.execute(
        text(
            "SELECT status, vendor_org_id, checked_by FROM buyer_vendor_relationships"
            " WHERE id = :id FOR UPDATE"
        ),
        {"id": relationship_id},
    ).first()
    if row is None:
        raise NotAvailable()
    if row.status not in allowed_from:
        raise Conflict(f"cannot {action.replace('_', ' ')} a vendor that is {row.status}")
    if action == "approve" and row.checked_by is not None and row.checked_by == actor.user_id:
        # Founder, V12: step 1 and step 2 are always done by two different people.
        raise Conflict("the person who checked this vendor cannot also approve it")
    if action == "mark_checked":
        problem = tax_check.blocking_problem(db, row.vendor_org_id)
        if problem:
            raise Conflict(f"GST / PAN check: {problem}")
        missing = compliance.missing_for_check(db, row.vendor_org_id)
        if missing:
            raise Conflict(
                "accept these documents first: " + ", ".join(m.replace("_", " ") for m in missing)
            )
    db.execute(
        text(
            "UPDATE buyer_vendor_relationships SET status = :s, status_reason = :r,"
            " checked_by = CASE WHEN :ck THEN CAST(:u AS uuid) ELSE checked_by END,"
            " checked_at = CASE WHEN :ck THEN now() ELSE checked_at END,"
            " check_note = CASE WHEN :ck THEN :r ELSE check_note END,"
            " approved_by = CASE WHEN :ap THEN CAST(:u AS uuid) ELSE approved_by END,"
            " approved_at = CASE WHEN :ap THEN now() ELSE approved_at END,"
            " updated_at = now() WHERE id = :id"
        ),
        {
            "s": to,
            "ck": action == "mark_checked",
            "ap": action == "approve",
            "r": reason,
            "u": actor.user_id,
            "id": relationship_id,
        },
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
