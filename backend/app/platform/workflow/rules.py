"""Approval rules: ladders, amount bands, approver chains and the reference presets.

Source: docs/founder-requirements/approval-matrix.md (journey PDF p.2-3, screens 03, 04,
17a). Amounts are whole paise; "up to X" includes X; the last band is open-ended.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.platform.access.public import buyer_role_codes
from app.platform.audit.public import record
from app.platform.organisations.public import business_model, rule_preset

LADDERS = ("requisition", "order", "payment")
MAX_BANDS = 8
# Roles that act only for their own projects (assigned in Project Teams / access scopes).
PROJECT_ROLES = frozenset({"project_manager", "engineer_in_charge"})
DEFAULT_PRESET = "simple"

LAKH = 100_000 * 100  # paise
CRORE = 100 * LAKH

PM, AF, CEO, SA = "procurement_manager", "accounts_finance", "ceo", "super_admin"
DH, EH, PRJ, EIC = "department_head", "engineering_head", "project_manager", "engineer_in_charge"


class InvalidRules(ValueError):
    pass


@dataclass(frozen=True)
class Band:
    up_to_paise: int | None  # None = no upper limit (last band)
    steps: tuple[str, ...]


def _b(up_to: int | None, *steps: str) -> Band:
    return Band(up_to, tuple(steps))


# Reference defaults. Requisition (JM p.2-3), order / vendor award (screenshot 03, JM p.3),
# payment (JM p.3: the same for every preset until confirmed, gap G2).
PAYMENT = (_b(5 * LAKH, SA), _b(None, SA, CEO))
PRESETS: dict[str, dict[str, tuple[Band, ...]]] = {
    "simple": {
        "requisition": (_b(None, PRJ),),
        "order": (_b(5 * LAKH, PM), _b(25 * LAKH, PM, AF), _b(None, PM, AF, CEO)),
        "payment": PAYMENT,
    },
    "small_business": {
        "requisition": (_b(1 * LAKH, PM), _b(None, PM, AF, SA)),
        "order": (_b(5 * LAKH, PM), _b(None, PM, SA)),
        "payment": PAYMENT,
    },
    "mid_size": {
        "requisition": (_b(10 * LAKH, PM, AF), _b(None, PM, AF, CEO)),
        "order": (
            _b(10 * LAKH, EH, PM),
            _b(50 * LAKH, EH, PM, AF, PRJ),
            _b(None, EH, PM, AF, PRJ, SA),
        ),
        "payment": PAYMENT,
    },
    "large_enterprise": {
        "requisition": (
            _b(2 * LAKH, PM),
            _b(25 * LAKH, DH, PM, AF),
            _b(5 * CRORE, DH, PM, AF, CEO),
            _b(None, DH, PM, AF, CEO, SA),
        ),
        # Above 2 Cr: JM p.3 says Super Admin is added; the exact chain is to be confirmed.
        "order": (
            _b(2 * LAKH, EIC, PM),
            _b(10 * LAKH, EIC, EH, PM),
            _b(50 * LAKH, EIC, EH, PM, AF),
            _b(2 * CRORE, EIC, EH, PM, AF, PRJ),
            _b(None, EIC, EH, PM, AF, PRJ, SA),
        ),
        "payment": PAYMENT,
    },
}


MANUFACTURER = "manufacturer"


def preset_bands(preset: str, ladder: str, model: str | None = None) -> list[Band]:
    """A preset's bands for one ladder, for this company's business type.

    In a manufacturer the Engineering Head replaces the Project Manager in the Simple
    requisition chain (approval-matrix.md; business-model-variations.md, JM p.2, p.4,
    p.5). Every other ladder and preset is the same for every business type."""
    bands = list(PRESETS[preset][ladder])
    if model == MANUFACTURER and preset == "simple" and ladder == "requisition":
        bands = [Band(b.up_to_paise, tuple(EH if r == PRJ else r for r in b.steps)) for b in bands]
    return bands


def validate(db: Session, ladder: str, bands: list[Band]) -> list[Band]:
    if ladder not in LADDERS:
        raise InvalidRules(f"ladder must be one of {', '.join(LADDERS)}")
    if not 1 <= len(bands) <= MAX_BANDS:
        raise InvalidRules(f"give 1 to {MAX_BANDS} amount bands")
    roles = buyer_role_codes(db)
    previous = 0
    for i, band in enumerate(bands, start=1):
        last = i == len(bands)
        if last and band.up_to_paise is not None:
            raise InvalidRules("the last band must have no upper limit")
        if not last:
            if band.up_to_paise is None:
                raise InvalidRules("only the last band may have no upper limit")
            if band.up_to_paise <= previous:
                raise InvalidRules("band limits must keep rising")
            previous = band.up_to_paise
        if not band.steps:
            raise InvalidRules(f"band {i} needs at least one approver")
        if len(set(band.steps)) != len(band.steps):
            raise InvalidRules(f"band {i} lists the same role twice")
        unknown = [r for r in band.steps if r not in roles]
        if unknown:
            raise InvalidRules(f"unknown role(s) in band {i}: {', '.join(unknown)}")
    return bands


def band_for(bands: list[Band], amount_paise: int) -> Band:
    for band in bands:
        if band.up_to_paise is None or amount_paise <= band.up_to_paise:
            return band
    return bands[-1]


# -- storage ---------------------------------------------------------------------------------


def _active_row(db: Session, ladder: str, project_id: uuid.UUID | None) -> Any:
    return db.execute(
        text(
            "SELECT id, ladder, project_id, version, preset, same_person_many_steps,"
            " created_by, created_at FROM approval_policies WHERE ladder = :l AND active"
            " AND project_id IS NOT DISTINCT FROM :p"
        ),
        {"l": ladder, "p": project_id},
    ).first()


def bands_of(db: Session, policy_id: uuid.UUID) -> list[Band]:
    rows = db.execute(
        text(
            "SELECT up_to_paise, steps FROM approval_policy_bands WHERE policy_id = :p"
            " ORDER BY band_no"
        ),
        {"p": policy_id},
    )
    return [Band(r.up_to_paise, tuple(r.steps)) for r in rows]


def _store(
    db: Session,
    *,
    org_id: uuid.UUID,
    ladder: str,
    project_id: uuid.UUID | None,
    bands: list[Band],
    preset: str | None,
    same_person_many_steps: bool,
    actor: uuid.UUID | None,
) -> uuid.UUID:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"wf:{org_id}:{ladder}"})
    current = _active_row(db, ladder, project_id)
    version = 1 + int(
        db.scalar(
            text(
                "SELECT coalesce(max(version), 0) FROM approval_policies WHERE ladder = :l"
                " AND project_id IS NOT DISTINCT FROM :p"
            ),
            {"l": ladder, "p": project_id},
        )
        or 0
    )
    if current is not None:
        db.execute(
            text("UPDATE approval_policies SET active = false WHERE id = :id"), {"id": current.id}
        )
    policy_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO approval_policies (id, org_id, ladder, project_id, version, preset,"
            " same_person_many_steps, created_by) VALUES (:id, :o, :l, :p, :v, :pr, :s, :u)"
        ),
        {
            "id": policy_id,
            "o": org_id,
            "l": ladder,
            "p": project_id,
            "v": version,
            "pr": preset,
            "s": same_person_many_steps,
            "u": actor,
        },
    )
    for n, band in enumerate(bands, start=1):
        db.execute(
            text(
                "INSERT INTO approval_policy_bands (policy_id, org_id, band_no, up_to_paise,"
                " steps) VALUES (:p, :o, :n, :u, :s)"
            ),
            {"p": policy_id, "o": org_id, "n": n, "u": band.up_to_paise, "s": list(band.steps)},
        )
    return policy_id


def company_default(db: Session, org_id: uuid.UUID, ladder: str) -> uuid.UUID:
    """The company's active rule for a ladder. A company that has not set one yet gets the
    reference default of its rule preset (Simple when none was chosen), created here."""
    row = _active_row(db, ladder, None)
    if row is not None:
        return uuid.UUID(str(row.id))
    preset = rule_preset(db, org_id) or DEFAULT_PRESET
    if preset not in PRESETS:
        preset = DEFAULT_PRESET
    return _store(
        db,
        org_id=org_id,
        ladder=ladder,
        project_id=None,
        bands=preset_bands(preset, ladder, business_model(db, org_id)),
        preset=preset,
        same_person_many_steps=False,
        actor=None,
    )


def policy_for(
    db: Session, org_id: uuid.UUID, ladder: str, project_id: uuid.UUID | None
) -> uuid.UUID:
    """The rule a new request uses: the project's own rule if it has one, else the
    company's."""
    if project_id is not None:
        row = _active_row(db, ladder, project_id)
        if row is not None:
            return uuid.UUID(str(row.id))
    return company_default(db, org_id, ladder)


def bulk_limit(db: Session, org_id: uuid.UUID) -> int | None:
    """Above this value (paise, ex-GST) a bulk order waits for approval: the prototype's
    `DB.bulkLimit()`, the upper limit of the company's second order band (of the first when
    there are only two, or the only band). None means no upper limit, so no approval."""
    bands = bands_of(db, company_default(db, org_id, "order"))
    if len(bands) > 1:
        return bands[min(1, len(bands) - 2)].up_to_paise
    return bands[0].up_to_paise if bands else None


def policy_view(db: Session, policy_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT id, ladder, project_id, version, preset, same_person_many_steps, active,"
            " created_by, created_at FROM approval_policies WHERE id = :id"
        ),
        {"id": policy_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return {
        **row._asdict(),
        "applies_to": "project" if row.project_id else "company",
        "bands": [
            {"band_no": n, "up_to_paise": b.up_to_paise, "steps": list(b.steps)}
            for n, b in enumerate(bands_of(db, policy_id), start=1)
        ],
    }


def get_rules(
    db: Session, principal: Principal, ladder: str, project_id: uuid.UUID | None
) -> dict[str, Any]:
    if ladder not in LADDERS:
        raise NotAvailable()
    view = policy_view(db, policy_for(db, principal.org_id, ladder, project_id))
    view["project_has_own_rule"] = project_id is not None and view["project_id"] == project_id
    return view


def history(db: Session, ladder: str, project_id: uuid.UUID | None) -> list[dict[str, Any]]:
    ids = db.scalars(
        text(
            "SELECT id FROM approval_policies WHERE ladder = :l"
            " AND project_id IS NOT DISTINCT FROM :p ORDER BY version DESC"
        ),
        {"l": ladder, "p": project_id},
    )
    return [policy_view(db, i) for i in ids]


def set_rules(
    db: Session,
    actor: Principal,
    ladder: str,
    bands: list[Band],
    *,
    project_id: uuid.UUID | None = None,
    same_person_many_steps: bool = False,
    preset: str | None = None,
) -> dict[str, Any]:
    validate(db, ladder, bands)
    policy_id = _store(
        db,
        org_id=actor.org_id,
        ladder=ladder,
        project_id=project_id,
        bands=bands,
        preset=preset,
        same_person_many_steps=same_person_many_steps,
        actor=actor.user_id,
    )
    record(
        db,
        org_id=actor.org_id,
        action="workflow.rules_changed",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="approval_policy",
        subject_id=str(policy_id),
        data={"ladder": ladder, "project_id": str(project_id) if project_id else None},
    )
    return policy_view(db, policy_id)


def revert_project(db: Session, actor: Principal, ladder: str, project_id: uuid.UUID) -> None:
    """The project goes back to the company's rule."""
    row = _active_row(db, ladder, project_id)
    if row is None:
        raise Conflict("this project already uses the company rule")
    db.execute(text("UPDATE approval_policies SET active = false WHERE id = :id"), {"id": row.id})
    record(
        db,
        org_id=actor.org_id,
        action="workflow.project_rule_removed",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="approval_policy",
        subject_id=str(row.id),
        data={"ladder": ladder, "project_id": str(project_id)},
    )


def apply_preset(db: Session, actor: Principal, preset: str) -> list[dict[str, Any]]:
    """Set the company rule of all three ladders to a reference preset."""
    if preset not in PRESETS:
        raise InvalidRules(f"preset must be one of {', '.join(PRESETS)}")
    model = business_model(db, actor.org_id)
    views = [
        set_rules(db, actor, ladder, preset_bands(preset, ladder, model), preset=preset)
        for ladder in LADDERS
    ]
    if not requisition_approval_on(db, actor.org_id):
        set_requisition_approval(db, actor, on=True)
    return views


# -- the requisition approval switch --------------------------------------------------------


def requisition_approval_on(db: Session, org_id: uuid.UUID) -> bool:
    """ "Require approval before procurement acts" (on unless the company switched it off)."""
    on = db.scalar(
        text("SELECT requisition_approval FROM approval_settings WHERE org_id = :o"),
        {"o": org_id},
    )
    return True if on is None else bool(on)


def settings_view(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    return {"requisition_approval": requisition_approval_on(db, org_id)}


def set_requisition_approval(db: Session, actor: Principal, *, on: bool) -> dict[str, Any]:
    """Switch requisition approval on or off for the company. Requests already in progress
    keep their chain; only requisitions sent from now on are affected."""
    db.execute(
        text(
            "INSERT INTO approval_settings (org_id, requisition_approval, changed_by)"
            " VALUES (:o, :on, :u) ON CONFLICT (org_id) DO UPDATE SET"
            " requisition_approval = :on, changed_by = :u, changed_at = now()"
        ),
        {"o": actor.org_id, "on": on, "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="workflow.requisition_approval_switched",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="approval_settings",
        subject_id=str(actor.org_id),
        data={"requisition_approval": on},
    )
    return settings_view(db, actor.org_id)


def presets_view(model: str | None = None) -> list[dict[str, Any]]:
    """The reference presets as this company's business type would get them."""
    return [
        {
            "preset": name,
            "ladders": {
                ladder: [
                    {"band_no": n, "up_to_paise": b.up_to_paise, "steps": list(b.steps)}
                    for n, b in enumerate(preset_bands(name, ladder, model), start=1)
                ]
                for ladder in ladders
            },
        }
        for name, ladders in PRESETS.items()
    ]
