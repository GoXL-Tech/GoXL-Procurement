"""The project's item list (BOQ) reaching the Master.

When a project is created its confirmed BOQ arrives here (`capex.boq_confirmed`), and every
material line becomes one of two things:

* **filled in by itself** - the line carries an item code, the Master has an active material
  with exactly that code and the same unit: the project gets that material with the BOQ's
  quantity, tender rate and CAPEX rate;
* **a proposal** - anything else. Codes are never made up (BRG-M1) and names are never guessed
  at (BRG-M2), so a person says which material of the Master it is, adds it as a new one with a
  code they type, or dismisses it.

Lines with the same code are added together, their rates averaged by quantity, because a
project holds one line per material. Figures somebody already set on the project by hand are
never overwritten.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.money import to_paise
from app.core.principal import Principal
from app.modules.materials import ledger, service
from app.platform.audit.public import record

PENDING, ACCEPTED, DISMISSED = "pending", "accepted", "dismissed"
NO_CODE = "the BOQ line has no item code"
UNKNOWN_CODE = "no active material in the Master has this code"
OTHER_UNIT = "the Master has this code with another unit"
ALREADY_SET = "this material already has figures on the project"


def _same_unit(one: str, other: str) -> bool:
    return one.strip().casefold() == other.strip().casefold()


def _average(parts: list[tuple[Decimal, int]]) -> int:
    """The rate of several lines together, weighted by quantity, to the nearest paisa."""
    quantity = sum((q for q, _ in parts), Decimal(0))
    if quantity <= 0:
        return parts[0][1]
    return to_paise(sum((q * r for q, r in parts), Decimal(0)) / quantity)


def _grouped(lines: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The BOQ's lines, those with one code and unit added together."""
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for line in lines:
        code = (line.get("item_code") or "").strip()
        key = (code, line["uom"].strip().casefold()) if code else ("", "", line["line_ref"])
        groups.setdefault(key, []).append(line)
    out = []
    for rows in groups.values():
        out.append(
            {
                **rows[0],
                "item_code": (rows[0].get("item_code") or "").strip() or None,
                "quantity": sum((Decimal(r["quantity"]) for r in rows), Decimal(0)),
                **{
                    rate: _average([(Decimal(r["quantity"]), r[rate]) for r in rows])
                    for rate in ("tender_rate_paise", "capex_rate_paise")
                },
            }
        )
    return out


def receive(
    db: Session, actor: Principal, project_id: uuid.UUID, draft_id: str, lines: list[dict[str, Any]]
) -> dict[str, int]:
    """Put a confirmed BOQ's material lines on the project, or propose them. Repeating it
    changes nothing."""
    counts = {"filled": 0, "proposed": 0}
    for line in _grouped(lines):
        item = _item_with_code(db, line["item_code"]) if line["item_code"] else None
        if item is None:
            reason = UNKNOWN_CODE if line["item_code"] else NO_CODE
        elif not _same_unit(item.unit, line["uom"]):
            reason = OTHER_UNIT
        else:
            current = _line(db, project_id, item.id)
            if current is None:
                service.set_project_line(
                    db,
                    actor,
                    project_id=project_id,
                    item_id=item.id,
                    tender_rate_paise=line["tender_rate_paise"],
                    capex_rate_paise=line["capex_rate_paise"],
                    approved_qty=str(line["quantity"]),
                    source="boq",
                    source_ref=f"boq:{draft_id}",
                    known_project=True,
                )
                counts["filled"] += 1
                continue
            if current.source_ref == f"boq:{draft_id}":
                continue  # this BOQ was already received
            reason = ALREADY_SET
        added = db.execute(
            text(
                "INSERT INTO material_boq_proposals (id, org_id, project_id, draft_id, line_ref,"
                " item_code, description, uom, category, quantity, tender_rate_paise,"
                " capex_rate_paise, reason)"
                " VALUES (:id, :o, :p, :d, :ref, :code, :desc, :uom, :cat, :qty, :tender,"
                " :capex, :why) ON CONFLICT (org_id, line_ref) DO NOTHING RETURNING id"
            ),
            {
                "id": uuid.uuid4(),
                "o": actor.org_id,
                "p": project_id,
                "d": draft_id,
                "ref": line["line_ref"],
                "code": line["item_code"],
                "desc": line["description"],
                "uom": line["uom"],
                "cat": line.get("category"),
                "qty": line["quantity"],
                "tender": line["tender_rate_paise"],
                "capex": line["capex_rate_paise"],
                "why": reason,
            },
        ).first()
        counts["proposed"] += added is not None
    return counts


def _item_with_code(db: Session, code: str) -> Any:
    return db.execute(
        text(
            "SELECT id, uom AS unit FROM material_items"
            " WHERE org_id = app_current_org() AND item_code = :c AND status = 'active'"
        ),
        {"c": code},
    ).one_or_none()


def _line(db: Session, project_id: uuid.UUID, item_id: uuid.UUID) -> Any:
    return db.execute(
        text(
            "SELECT * FROM material_project_lines WHERE org_id = app_current_org()"
            " AND project_id = :p AND item_id = :i FOR UPDATE"
        ),
        {"p": project_id, "i": item_id},
    ).one_or_none()


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "item_code": row.item_code,
        "description": row.description,
        "uom": row.uom,
        "category": row.category,
        "quantity": f"{row.quantity.normalize():f}",
        "tender_rate_paise": row.tender_rate_paise,
        "capex_rate_paise": row.capex_rate_paise,
        "reason": row.reason,
        "status": row.status,
        "item_id": str(row.item_id) if row.item_id else None,
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "decided_at": row.decided_at,
        "created_at": row.created_at,
    }


def listing(
    db: Session, actor: Principal, project_id: uuid.UUID, status: str | None = PENDING
) -> list[dict[str, Any]]:
    """One project's proposals, in the BOQ's order of arrival."""
    service.ensure_project(db, actor, project_id, reading=True)
    rows = db.execute(
        text(
            "SELECT * FROM material_boq_proposals WHERE org_id = app_current_org()"
            " AND project_id = :p AND (CAST(:s AS text) IS NULL OR status = :s)"
            " ORDER BY created_at, description, id"
        ),
        {"p": project_id, "s": status},
    )
    return [_view(r) for r in rows]


def _open(db: Session, actor: Principal, proposal_id: uuid.UUID) -> Any:
    row = db.execute(
        text(
            "SELECT * FROM material_boq_proposals WHERE org_id = app_current_org()"
            " AND id = :id FOR UPDATE"
        ),
        {"id": proposal_id},
    ).one_or_none()
    if row is None:
        raise LookupError("proposal")
    service.ensure_project(db, actor, row.project_id)
    if row.status != PENDING:
        raise service.InvalidMaterial(f"this BOQ line is already {row.status}")
    return row


def accept(
    db: Session,
    actor: Principal,
    proposal_id: uuid.UUID,
    *,
    item_id: uuid.UUID | None = None,
    new_code: str | None = None,
) -> dict[str, Any]:
    """Say which material a BOQ line is: one of the Master's, or a new one with this code.

    A second BOQ line for the same material is added to the first. Figures set by hand are not
    touched: the person changes those on the project line itself."""
    row = _open(db, actor, proposal_id)
    if (item_id is None) == (new_code is None):
        raise service.InvalidMaterial("choose a material of the Master, or give the new one a code")
    if item_id is None:
        assert new_code is not None
        created = service.create_item(
            db,
            actor,
            item_code=new_code,
            description=row.description,
            uom=row.uom,
            source="boq",
            source_ref=f"boq:{row.draft_id}",
        )
        item_id = uuid.UUID(created["id"])
    item = service.get_item(db, item_id)
    if item["status"] != "active":
        raise service.InvalidMaterial("that material is switched off in the Master")
    if not _same_unit(item["uom"], row.uom):
        raise service.InvalidMaterial(
            f"the BOQ line is in {row.uom} and this material is in {item['uom']}"
        )
    quantity, tender, capex = row.quantity, row.tender_rate_paise, row.capex_rate_paise
    current = _line(db, row.project_id, item_id)
    if current is not None:
        if current.source != "boq" or current.approved_qty is None:
            raise service.InvalidMaterial(
                "this material already has figures on the project; change them there, then"
                " dismiss this line"
            )
        have = current.approved_qty
        tender = _average([(have, current.tender_rate_paise or 0), (quantity, tender)])
        capex = _average([(have, current.capex_rate_paise or 0), (quantity, capex)])
        quantity = have + quantity
    service.set_project_line(
        db,
        actor,
        project_id=row.project_id,
        item_id=item_id,
        tender_rate_paise=tender,
        capex_rate_paise=capex,
        benchmark_rate_paise=current.benchmark_rate_paise if current is not None else None,
        approved_qty=str(quantity),
        source="boq",
        source_ref=f"boq:{row.draft_id}",
    )
    return _decide(db, actor, row.id, ACCEPTED, item_id)


def dismiss(db: Session, actor: Principal, proposal_id: uuid.UUID) -> dict[str, Any]:
    """This BOQ line is not wanted in the Master. The CAPEX plan keeps it either way."""
    return _decide(db, actor, _open(db, actor, proposal_id).id, DISMISSED, None)


def _decide(
    db: Session, actor: Principal, proposal_id: uuid.UUID, status: str, item_id: uuid.UUID | None
) -> dict[str, Any]:
    row = db.execute(
        text(
            "UPDATE material_boq_proposals SET status = :s, item_id = :i, decided_by = :by,"
            " decided_at = now() WHERE org_id = app_current_org() AND id = :id RETURNING *"
        ),
        {"s": status, "i": item_id, "by": actor.user_id, "id": proposal_id},
    ).one()
    record(
        db,
        org_id=actor.org_id,
        action=f"materials.boq_line_{status}",
        actor_user_id=actor.user_id,
        subject_type="material_boq_proposal",
        subject_id=str(proposal_id),
        data={"project_id": str(row.project_id), "item_id": str(item_id) if item_id else None},
    )
    return _view(row)


def accept_all(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, int]:
    """A person adds every waiting line that already carries a suggested code, in one go: as
    the Master's material with that code when there is one by now, otherwise as a new one.
    Lines that need a decision (no code, another unit, figures set by hand) stay."""
    service.ensure_project(db, actor, project_id)
    rows = db.execute(
        text(
            "SELECT id, item_code FROM material_boq_proposals WHERE org_id = app_current_org()"
            " AND project_id = :p AND status = 'pending' AND item_code IS NOT NULL"
            " AND reason = :why ORDER BY item_code, id"
        ),
        {"p": project_id, "why": UNKNOWN_CODE},
    ).all()
    for row in rows:
        known = _item_with_code(db, row.item_code)
        if known is not None:
            accept(db, actor, row.id, item_id=known.id)
        else:
            accept(db, actor, row.id, new_code=row.item_code)
    return {"added": len(rows)}


def revise(
    db: Session, actor: Principal, project_id: uuid.UUID, boq_id: str, lines: list[dict[str, Any]]
) -> None:
    """The BOQ changed after it arrived (an approved revision, another cost or rule). Each
    line carries its new full quantity and rate. A waiting line is updated; one already on the
    project follows, but never below what is ordered; figures somebody set by hand stay."""
    for line in lines:
        code, quantity = line["item_code"], Decimal(line["quantity"])
        proposal = db.execute(
            text(
                "UPDATE material_boq_proposals"
                " SET quantity = CASE WHEN :q > 0 THEN :q ELSE quantity END,"
                " tender_rate_paise = :t, capex_rate_paise = :c"
                " WHERE id = (SELECT id FROM material_boq_proposals"
                " WHERE org_id = app_current_org()"
                " AND project_id = :p AND item_code = :code"
                " ORDER BY status = 'pending' DESC, created_at DESC, id LIMIT 1)"
                " RETURNING id, status, item_id"
            ),
            {
                "q": quantity,
                "t": line["tender_rate_paise"],
                "c": line["capex_rate_paise"],
                "p": project_id,
                "code": code,
            },
        ).one_or_none()
        if proposal is not None and proposal.status != ACCEPTED:
            if proposal.status == PENDING and quantity == 0:
                _decide(db, actor, proposal.id, DISMISSED, None)
            continue
        item_id = proposal.item_id if proposal is not None else None
        if item_id is None and (known := _item_with_code(db, code)) is not None:
            item_id = known.id
        current = _line(db, project_id, item_id) if item_id is not None else None
        if current is None:
            if quantity > 0:
                receive(db, actor, project_id, boq_id, [line])
            continue
        if item_id is None or current.source != "boq":
            continue
        # Several BOQ lines may have been accepted as this one material: they count together.
        parts = [
            (r.quantity, r.capex_rate_paise)
            for r in db.execute(
                text(
                    "SELECT quantity, capex_rate_paise FROM material_boq_proposals"
                    " WHERE org_id = app_current_org() AND project_id = :p AND item_id = :i"
                    " AND status = 'accepted' AND id <> coalesce(:me, id)"
                ),
                {"p": project_id, "i": item_id, "me": proposal.id if proposal else None},
            )
        ] + [(quantity, line["capex_rate_paise"])]
        rate = _average(parts)
        ordered = Decimal(ledger.quantities(db, current.id)["net_ordered"])
        service.set_project_line(
            db,
            actor,
            project_id=project_id,
            item_id=item_id,
            tender_rate_paise=rate,
            capex_rate_paise=rate,
            benchmark_rate_paise=current.benchmark_rate_paise,
            approved_qty=str(max(sum((q for q, _ in parts), Decimal(0)), ordered)),
            source="boq",
            source_ref=f"boq:{boq_id}",
            known_project=True,
        )
