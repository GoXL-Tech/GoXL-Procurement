"""Consumption norms: how much one unit of work uses.

The standard norms come from the approved design and stay in code; a company that changes one
keeps its own copy of it, and can go back. A norm it adds has a code starting with U. The
rules the team has agreed on (`rules.py`) are applied in front of them.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.costing.reference import NORMS, unit_of, words_pattern

_STANDARD = {n["code"]: n for n in NORMS}
_COLUMNS = ("code", "work", "words", "unit", "item", "item_unit", "per", "rate_paise", "kind",
            "source")  # fmt: skip


def listing(db: Session) -> list[dict[str, Any]]:
    """Every norm, a company's own figures over the standard ones."""
    rows = db.execute(text("SELECT * FROM costing_norms ORDER BY code")).mappings()
    own = {r["code"]: dict(r) for r in rows}
    out = []
    for code, norm in _STANDARD.items():
        mine = own.pop(code, None)
        out.append(
            {
                **norm,
                "on": True,
                **({k: mine[k] for k in ("per", "rate_paise")} if mine else {}),
                **({"on": mine["is_on"]} if mine else {}),
                "changed": mine is not None,
                "own": False,
            }
        )
    for mine in own.values():
        out.append(
            {
                **{k: mine[k] for k in _COLUMNS},
                "match": words_pattern(mine["words"] or mine["work"]),
                "on": mine["is_on"],
                "changed": False,
                "own": True,
            }
        )
    for norm in out:
        norm["per"] = f"{Decimal(str(norm['per'])).normalize():f}"
    return out


def applied(db: Session, *, without: str | None = None) -> list[dict[str, Any]]:
    """What the cost engine works with: the agreed rules first, then the norms."""
    rows = db.execute(
        text(
            "SELECT id, kind, words, unit, item, item_unit, amount, rate_paise FROM costing_rules"
            " WHERE status = 'agreed' AND kind IN ('use', 'waste') ORDER BY written_at DESC, id"
        )
    ).mappings()
    return [as_norm(dict(r)) for r in rows if str(r["id"]) != without] + listing(db)


def as_norm(rule: dict[str, Any]) -> dict[str, Any]:
    waste = rule["kind"] == "waste"
    return {
        "code": str(rule.get("id") or "preview"),
        "work": "Our rule",
        "match": words_pattern(rule["words"]),
        "unit": "*" if waste else unit_of(rule["unit"]),
        "item": f"extra wastage ({rule['words']})" if waste else rule["item"],
        "item_unit": "%" if waste else rule["item_unit"],
        "per": rule["amount"],
        "rate_paise": 0 if waste else int(rule.get("rate_paise") or 0),
        "kind": "waste" if waste else "consumable",
        "on": True,
    }


def change(
    db: Session,
    actor: Principal,
    code: str,
    *,
    per: Decimal | None = None,
    rate_paise: int | None = None,
    on: bool | None = None,
) -> None:
    now = next((n for n in listing(db) if n["code"] == code), None)
    if now is None:
        raise NotAvailable()
    db.execute(
        text(
            "INSERT INTO costing_norms (org_id, code, work, words, unit, item, item_unit, per,"
            " rate_paise, kind, source, is_on, updated_by) VALUES (:o, :code, :work, :words,"
            " :unit, :item, :item_unit, :per, :rate, :kind, :source, :on, :by)"
            " ON CONFLICT (org_id, code) DO UPDATE SET per = :per, rate_paise = :rate,"
            " is_on = :on, updated_by = :by, updated_at = now()"
        ),
        {
            **{k: now.get(k) for k in _COLUMNS},
            "o": actor.org_id,
            "per": per if per is not None else Decimal(now["per"]),
            "rate": rate_paise if rate_paise is not None else now["rate_paise"],
            "on": on if on is not None else now["on"],
            "by": actor.user_id,
        },
    )


def add(db: Session, actor: Principal, values: dict[str, Any]) -> None:
    last = db.scalar(
        text(
            "SELECT coalesce(max(CAST(substr(code, 2) AS integer)), 0) FROM costing_norms"
            " WHERE code LIKE 'U%'"
        )
    )
    if int(last or 0) >= 500:
        raise Conflict("a company keeps at most 500 norms of its own")
    db.execute(
        text(
            "INSERT INTO costing_norms (org_id, code, work, words, unit, item, item_unit, per,"
            " rate_paise, kind, source, updated_by) VALUES (:o, :code, :work, :words, :unit,"
            " :item, :item_unit, :per, :rate_paise, :kind, 'Added by the company', :by)"
        ),
        {
            **values,
            "unit": unit_of(values["unit"]),
            "o": actor.org_id,
            "code": f"U{int(last or 0) + 1:03d}",
            "by": actor.user_id,
        },
    )


def restore(db: Session) -> None:
    """The standard figures again. Norms the company added are its own and stay."""
    db.execute(text("DELETE FROM costing_norms WHERE code NOT LIKE 'U%'"))


def remove(db: Session, code: str) -> None:
    gone = db.scalar(
        text("DELETE FROM costing_norms WHERE code = :c AND code LIKE 'U%' RETURNING code"),
        {"c": code},
    )
    if gone is None:
        raise NotAvailable()
