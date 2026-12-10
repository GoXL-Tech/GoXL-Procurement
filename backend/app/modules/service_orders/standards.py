"""The company's standard TDS and retention for service / work orders (founder, S1 / S2,
10 Dec 2026): set by the company (Super Admin, `service_orders.standards`) before any
service order is released. A new order takes the standard; the order form can still pick
another of the prototype's TDS choices or retention % for that order.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.audit.public import record

# The prototype's TDS choices (Service Orders, new order form): code -> (rate, label).
TDS_CHOICES: dict[str, tuple[int, str]] = {
    "194C_individual": (100, "1% - individual / HUF contractor (section 194C)"),
    "194C_company": (200, "2% - company / firm contractor (section 194C)"),
    "194J": (1000, "10% - professional / technical fees (section 194J)"),
    "none": (0, "0% - none"),
}
BY_RATE = {bp: code for code, (bp, _) in TDS_CHOICES.items()}


class InvalidStandards(ValueError):
    pass


def section_for(bp: int) -> str | None:
    """The TDS choice that has exactly this rate, if any."""
    return BY_RATE.get(int(bp))


def get(db: Session) -> dict[str, Any] | None:
    row = db.execute(
        text(
            "SELECT tds_section, tds_bp, retention_bp, updated_by, updated_at"
            " FROM service_order_standards WHERE org_id = app_current_org()"
        )
    ).first()
    return dict(row._asdict()) if row else None


def view(db: Session) -> dict[str, Any]:
    current = get(db)
    return {
        "set": current is not None,
        **(current or {"tds_section": None, "tds_bp": None, "retention_bp": None}),
        "tds_choices": [
            {"code": c, "tds_bp": bp, "label": label} for c, (bp, label) in TDS_CHOICES.items()
        ],
    }


def put(db: Session, actor: Principal, *, tds_section: str, retention_bp: int) -> dict[str, Any]:
    if tds_section not in TDS_CHOICES:
        raise InvalidStandards(f"unknown TDS choice {tds_section!r}")
    if not 0 <= int(retention_bp) <= 2500:
        raise InvalidStandards("retention must be between 0 and 25%")
    before = get(db)
    tds_bp = TDS_CHOICES[tds_section][0]
    db.execute(
        text(
            "INSERT INTO service_order_standards (org_id, tds_section, tds_bp, retention_bp,"
            " updated_by) VALUES (app_current_org(), :s, :t, :r, :u)"
            " ON CONFLICT (org_id) DO UPDATE SET tds_section = :s, tds_bp = :t,"
            " retention_bp = :r, updated_by = :u, updated_at = now()"
        ),
        {"s": tds_section, "t": tds_bp, "r": retention_bp, "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="service_orders.standards_set",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="service_order_standards",
        subject_id=str(actor.org_id),
        data={
            "before": None
            if before is None
            else {k: before[k] for k in ("tds_section", "tds_bp", "retention_bp")},
            "after": {"tds_section": tds_section, "tds_bp": tds_bp, "retention_bp": retention_bp},
        },
    )
    return view(db)
