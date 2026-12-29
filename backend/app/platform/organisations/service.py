"""Organisation configuration (Super Admin) and lifecycle (Platform Administrator)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.platform.audit.public import record
from app.platform.organisations.public import (
    BUSINESS_MODELS,
    COMPANY_SIZES,
    OrgStatus,
    get_kind,
    get_status,
)

PROFILE_FIELDS = (
    "address",
    "city",
    "state",
    "employees",
    "purchase_team_size",
    "sites",
    "cin",
    "contact_name",
    "contact_email",
    "contact_phone",
)


def read(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "SELECT o.id, o.kind, o.status, p.legal_name, p.gstin, p.pan, p.cin, p.address,"
                " p.city, p.state, p.employees, p.purchase_team_size, p.sites, p.contact_name,"
                " p.contact_email, p.contact_phone, p.gstin_status, p.pan_status,"
                " s.business_model, s.company_size, s.company_size_suggested, s.rule_preset,"
                " s.min_quotations, s.stock_guard, s.match_tolerance_bp,"
                " s.non_l1_reason_required, s.gst_hold_enabled,"
                " s.capex_justification_required, b.terminology"
                " FROM organisations o"
                " LEFT JOIN organisation_profiles p ON p.org_id = o.id"
                " LEFT JOIN organisation_settings s ON s.org_id = o.id"
                " LEFT JOIN business_model_profiles b ON b.code = s.business_model"
                " WHERE o.id = :o"
            ),
            {"o": org_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotAvailable()
    return dict(row)


def update_profile(
    db: Session, *, org_id: uuid.UUID, actor: uuid.UUID, changes: dict[str, Any]
) -> None:
    unknown = set(changes) - set(PROFILE_FIELDS)
    if unknown:
        raise Conflict(f"fields not editable here: {sorted(unknown)}")
    if not changes:
        return
    sets = ", ".join(f"{k} = :{k}" for k in changes)
    db.execute(
        text(f"UPDATE organisation_profiles SET {sets}, updated_at = now() WHERE org_id = :o"),  # noqa: S608
        {**changes, "o": org_id},
    )
    record(
        db,
        org_id=org_id,
        action="organisation.profile_updated",
        actor_user_id=actor,
        data={"fields": sorted(changes)},
    )


def apply_rule_preset(db: Session, *, org_id: uuid.UUID, actor: uuid.UUID, code: str) -> None:
    """Copy a preset's documented rule values. Approval ladders are applied in PR 6."""
    preset = db.execute(
        text(
            "SELECT code, min_quotations, stock_guard, match_tolerance_bp"
            " FROM rule_presets WHERE code = :c"
        ),
        {"c": code},
    ).first()
    if preset is None:
        raise NotAvailable()
    db.execute(
        text(
            "UPDATE organisation_settings SET rule_preset = :c, min_quotations = :q,"
            " stock_guard = :g, match_tolerance_bp = :t, updated_by = :a, updated_at = now()"
            " WHERE org_id = :o"
        ),
        {
            "c": preset.code,
            "q": preset.min_quotations,
            "g": preset.stock_guard,
            "t": preset.match_tolerance_bp,
            "a": actor,
            "o": org_id,
        },
    )
    record(
        db,
        org_id=org_id,
        action="organisation.rule_preset_applied",
        actor_user_id=actor,
        data={"preset": code},
    )


RULE_FIELDS = {
    "company_size",
    "business_model",
    "min_quotations",
    "stock_guard",
    # The planner's release-RFQ-by rule (BRG-C3): the company's own head-start before a
    # vendor's lead time, and how near "due soon" is.
    "rfq_buffer_days",
    "plan_due_soon_days",
    "match_tolerance_bp",
    "non_l1_reason_required",
    "gst_hold_enabled",
    "capex_justification_required",
}


def update_rules(
    db: Session, *, org_id: uuid.UUID, actor: uuid.UUID, changes: dict[str, Any]
) -> None:
    unknown = set(changes) - RULE_FIELDS
    if unknown:
        raise Conflict(f"unknown rules: {sorted(unknown)}")
    if "company_size" in changes and changes["company_size"] not in COMPANY_SIZES:
        raise Conflict("company size must be small, medium or large")
    if "business_model" in changes and changes["business_model"] not in BUSINESS_MODELS:
        raise Conflict("unknown business model")
    if not changes:
        return
    sets = ", ".join(f"{k} = :{k}" for k in changes)
    db.execute(
        text(
            f"UPDATE organisation_settings SET {sets}, updated_by = :a, updated_at = now()"  # noqa: S608
            " WHERE org_id = :o"
        ),
        {**changes, "a": actor, "o": org_id},
    )
    record(
        db,
        org_id=org_id,
        action="organisation.rules_updated",
        actor_user_id=actor,
        data={"changes": changes},
    )


TRANSITIONS = {
    "activate": ({OrgStatus.PENDING_ACTIVATION}, OrgStatus.ACTIVE),
    "suspend": ({OrgStatus.ACTIVE}, OrgStatus.SUSPENDED),
    "reinstate": ({OrgStatus.SUSPENDED}, OrgStatus.ACTIVE),
}


AUDIT_ACTION = {
    "activate": "organisation.activated",
    "suspend": "organisation.suspended",
    "reinstate": "organisation.reinstated",
}


def change_status(
    db: Session,
    *,
    org_id: uuid.UUID,
    action: str,
    actor: uuid.UUID,
    actor_org: uuid.UUID,
    reason: str | None,
) -> OrgStatus:
    """Platform context only (enforced by RLS: only app_is_platform() may update)."""
    allowed_from, to = TRANSITIONS[action]
    current = get_status(db, org_id)
    if current is None or get_kind(db, org_id) == "platform":
        raise NotAvailable()
    if current not in allowed_from:
        raise Conflict(f"cannot {action} an organisation that is {current.value}")
    db.execute(
        text("UPDATE organisations SET status = :s WHERE id = :o"), {"s": to.value, "o": org_id}
    )
    record(
        db,
        org_id=org_id,
        action=AUDIT_ACTION[action],
        actor_user_id=actor,
        actor_org_id=actor_org,
        data={"from": current.value, "to": to.value, "reason": reason},
    )
    return to


def list_by_status(db: Session, status: str | None) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            text(
                "SELECT o.id, o.kind, o.name, o.status, o.created_at, p.gstin, p.pan,"
                " p.gstin_status, p.pan_status, p.city, p.state FROM organisations o"
                " LEFT JOIN organisation_profiles p ON p.org_id = o.id"
                " WHERE o.kind <> 'platform' AND (CAST(:s AS text) IS NULL OR o.status = :s)"
                " ORDER BY o.created_at"
            ),
            {"s": status},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]
