"""A revised BOQ, or an item outside it, approved before anything is bought for it.

A revised file is compared line by line with what the project has: added, changed, removed,
and what each does to the contract value. Nothing changes until somebody other than the person
who sent it approves; then the lines change, and with them the limits and the items to buy.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.money import to_paise
from app.core.principal import Principal
from app.modules.costing import reader, service
from app.modules.costing.reference import makes_in, unit_of
from app.platform.projects.public import require_visible

CAPABILITY = "costing.revisions"
CREATE = "costing.create"  # the Super Admin's own right: may decide what they sent


def _key(line: dict[str, Any]) -> str:
    return f"{line['sheet']}|{line['code']}|{line['name'][:60]}|{line['unit']}".casefold()


def _side(line: dict[str, Any] | None) -> dict[str, Any] | None:
    if line is None:
        return None
    return {
        "id": line.get("id"),
        "code": line["code"],
        "name": line["name"],
        "unit": line["unit"],
        "quantity": f"{line['quantity'].normalize():f}",
        "rate_paise": line["rate_paise"],
    }


def _worth(line: dict[str, Any] | None, other: dict[str, Any] | None = None) -> int:
    if line is None:
        return 0
    rate = line["rate_paise"] or (other["rate_paise"] if other else 0)
    return to_paise(line["quantity"] * rate)


def compare(have: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    left: dict[str, list[dict[str, Any]]] = {}
    for line in have:
        if line["included"]:
            left.setdefault(_key(line), []).append(line)
    out = []
    for line in new:
        if not line["included"]:
            continue
        same = left.get(_key(line))
        old = same.pop(0) if same else None
        if old is None:
            out.append(_change("added", None, line))
        elif abs(old["quantity"] - line["quantity"]) > Decimal("0.001") or (
            line["rate_paise"] and line["rate_paise"] != old["rate_paise"]
        ):
            out.append(_change("changed", old, line))
    out += [_change("removed", old, None) for rest in left.values() for old in rest]
    return out


def _change(kind: str, old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "kind": kind,
        "old": _side(old),
        "new": _side(new),
        "impact_paise": _worth(new, old) - _worth(old),
        "line": {**new, "quantity": str(new["quantity"])} if kind == "added" and new else None,
    }


def upload(
    db: Session, actor: Principal, project_id: uuid.UUID, *, filename: str, data: bytes
) -> dict[str, Any]:
    require_visible(db, actor, project_id)
    service._boq(db, project_id)
    found = service.read_file(data, filename)
    changes = compare(service.lines_of(db, project_id), found["lines"])
    if not changes:
        raise Conflict("no difference was found between this file and the project's BOQ")
    revision_id = uuid.uuid4()
    document = service.keep_file(db, actor, filename, data, ("costing_revision", str(revision_id)))
    return _save(db, actor, project_id, revision_id, "revision", filename, changes, document)


def add_extra(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    description: str,
    unit: str,
    quantity: Decimal,
    rate_paise: int,
) -> dict[str, Any]:
    require_visible(db, actor, project_id)
    service._boq(db, project_id)
    count = db.scalar(
        text("SELECT count(*) FROM costing_revisions WHERE project_id = :p AND kind = 'extra'"),
        {"p": project_id},
    )
    words = description.strip()
    line = {
        "sheet": "Extra",
        "code": f"EX-{int(count or 0) + 1}",
        "section": "Extra items",
        "parent": "",
        "name": words,
        "description": words,
        "unit": unit_of(unit),
        "quantity": quantity,
        "rate_paise": rate_paise,
        "line_type": reader.line_type(words),
        "trade": reader.trade_of(words),
        "free_issue": False,
        "rate_only": False,
        "included": True,
        "makes": makes_in(words),
        "flags": [],
    }
    return _save(
        db, actor, project_id, uuid.uuid4(), "extra", words[:255], [_change("added", None, line)]
    )


def _save(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    kind: str,
    name: str,
    changes: list[dict[str, Any]],
    document_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    impact = sum(c["impact_paise"] for c in changes)
    db.execute(
        text(
            "INSERT INTO costing_revisions (id, org_id, project_id, kind, name, document_id,"
            " changes, impact_paise, raised_by) VALUES (:id, :o, :p, :k, :n, :d,"
            " CAST(:c AS jsonb), :i, :by)"
        ),
        {
            "id": revision_id,
            "o": actor.org_id,
            "p": project_id,
            "k": kind,
            "n": name[:255],
            "d": document_id,
            "c": json.dumps(changes),
            "i": impact,
            "by": actor.user_id,
        },
    )
    service._audit(db, actor, "revision_raised", project_id, name=name[:255], impact_paise=impact)
    return _view(_row(db, revision_id))


def _row(db: Session, revision_id: uuid.UUID, *, lock: bool = False) -> Any:
    sql = "SELECT * FROM costing_revisions WHERE id = :id"
    if lock:
        sql += " FOR UPDATE"
    row = db.execute(text(sql), {"id": revision_id}).one_or_none()
    if row is None:
        raise NotAvailable()
    return row


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "kind": row.kind,
        "name": row.name,
        "document_id": str(row.document_id) if row.document_id else None,
        "status": row.status,
        "impact_paise": row.impact_paise,
        "raised_by": str(row.raised_by),
        "raised_at": row.raised_at,
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "decided_at": row.decided_at,
        "reason": row.reason,
        "changes": [{k: v for k, v in c.items() if k != "line"} for c in row.changes],
    }


def listing(db: Session, actor: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
    require_visible(db, actor, project_id)
    rows = db.execute(
        text("SELECT * FROM costing_revisions WHERE project_id = :p ORDER BY raised_at DESC, id"),
        {"p": project_id},
    ).all()
    return [_view(r) for r in rows]


def decide(
    db: Session,
    actor: Principal,
    revision_id: uuid.UUID,
    *,
    approve: bool,
    reason: str | None = None,
) -> dict[str, Any]:
    row = _row(db, revision_id, lock=True)
    require_visible(db, actor, row.project_id)
    if row.status != "waiting":
        raise Conflict(f"this change is already {row.status}")
    if row.raised_by == actor.user_id and CREATE not in actor.permissions:
        raise Conflict("somebody other than the person who sent this change decides it")
    if not approve and not (reason or "").strip():
        raise Conflict("say why it is rejected")
    if approve:
        _apply(db, actor, row.project_id, row.changes)
    db.execute(
        text(
            "UPDATE costing_revisions SET status = :s, decided_by = :by, decided_at = now(),"
            " reason = :r WHERE id = :id"
        ),
        {
            "s": "approved" if approve else "rejected",
            "by": actor.user_id,
            "r": (reason or "").strip() or None,
            "id": revision_id,
        },
    )
    if approve:
        service.refresh(db, actor, row.project_id)
    service._audit(
        db,
        actor,
        "revision_approved" if approve else "revision_rejected",
        row.project_id,
        name=row.name,
        impact_paise=row.impact_paise,
    )
    return _view(_row(db, revision_id))


def _apply(
    db: Session, actor: Principal, project_id: uuid.UUID, changes: list[dict[str, Any]]
) -> None:
    """A change is approved for what it was compared with. If the line has moved on since, the
    file has to be compared again rather than quietly overwrite it."""
    service._boq(db, project_id, lock=True)
    have = {x["id"]: x for x in service.lines_of(db, project_id)}
    position = max((x["position"] for x in have.values()), default=-1)
    for change in changes:
        if change["kind"] == "added":
            position += 1
            line = {**change["line"], "id": str(uuid.uuid4())}
            line["quantity"] = Decimal(line["quantity"])
            service.insert_line(db, actor, project_id, line, position)
            continue
        old = change["old"]
        line = have.get(old["id"], {})
        if (
            not line
            or not line["included"]
            or line["quantity"] != Decimal(old["quantity"])
            or line["rate_paise"] != old["rate_paise"]
        ):
            raise Conflict(
                f"line {old['code']} has changed since this was sent; upload the file again"
            )
        if change["kind"] == "removed":
            values: dict[str, Any] = {"included": False}
        else:
            new = change["new"]
            values = {"quantity": Decimal(new["quantity"])}
            if new["rate_paise"]:
                values["rate_paise"] = new["rate_paise"]
        service._set(
            db,
            "costing_lines",
            "id",
            uuid.UUID(old["id"]),
            {**values, "updated_by": actor.user_id},
        )
