"""A rupee market rate from the official index (founder decision MR-1, 10 Dec 2026).

The official source is a price index, not a rupee rate. The founder decided: start from
the Material Master rate and move it with the index; the company can change it.

A company links a material (Material Master item) to one index item from a starting
month. Each of that material's lines then gets

    rupee market rate = starting rate x index (latest month) / index (starting month)

where the starting rate is the line's Material Master benchmark rate, or a starting rate
the company typed in for the material. The starting month is by default the latest month
of the index when the link is made, so the rupee rate starts equal to the Material Master
rate and moves with the index from then on. The 12-month movement of the linked index
item is shown beside it.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal
from app.modules.market_rates import service
from app.modules.market_rates.basket import BASKET
from app.platform.audit.public import record

NAMES = {c.code: c.name for c in BASKET}


class InvalidLink(ValueError):
    pass


def _points(db: Session) -> dict[str, dict[date, float]]:
    current = service._current(db)
    if current is None:
        return {}
    return {code: dict(points) for code, points in service._series(db, current.id).items()}


def links(db: Session) -> dict[str, dict[str, Any]]:
    """This company's links, by item id."""
    rows = db.execute(
        text(
            "SELECT item_id, commodity_code, base_month, base_rate_paise, updated_by, updated_at"
            " FROM market_rate_links WHERE org_id = app_current_org()"
        )
    ).mappings()
    return {str(r["item_id"]): dict(r) for r in rows}


def rupee(
    link: dict[str, Any] | None,
    material_rate_paise: int | None,
    points: dict[str, dict[date, float]],
) -> dict[str, Any] | None:
    """The rupee market rate of one line, with how it was reached; None without a link,
    a starting rate or the index months it needs."""
    if link is None:
        return None
    series = points.get(link["commodity_code"], {})
    if not series:
        return None
    latest = max(series)
    start_rate = link["base_rate_paise"] or material_rate_paise
    at_start = series.get(link["base_month"])
    if not start_rate or not at_start:
        return None
    now = series[latest]
    rate = int(
        (Decimal(start_rate) * Decimal(str(now)) / Decimal(str(at_start))).quantize(
            Decimal(1), ROUND_HALF_UP
        )
    )
    year_ago = series.get(service._shift(latest, -12))
    return {
        "rate_paise": rate,
        "commodity_code": link["commodity_code"],
        "commodity": NAMES.get(link["commodity_code"]),
        "start_rate_paise": start_rate,
        "start_rate_from": "company" if link["base_rate_paise"] else "material_master",
        "start_month": link["base_month"],
        "start_index": at_start,
        "latest_month": latest,
        "latest_index": now,
        "movement_12m_bp": int(
            (
                (Decimal(str(now)) - Decimal(str(year_ago))) * 10000 / Decimal(str(year_ago))
            ).quantize(Decimal(1), ROUND_HALF_UP)
        )
        if year_ago
        else None,
    }


def rate_of(db: Session, item_id: uuid.UUID, material_rate_paise: int | None) -> int | None:
    """Today's rupee market rate of one material, for another module; None when the company
    has not linked it to the index, or the index has no figure for its starting month."""
    link = links(db).get(str(item_id))
    if link is None:
        return None
    found = rupee(link, material_rate_paise, _points(db))
    return int(found["rate_paise"]) if found else None


def set_link(
    db: Session,
    actor: Principal,
    item_id: uuid.UUID,
    *,
    commodity_code: str,
    base_month: date | None = None,
    base_rate_paise: int | None = None,
) -> dict[str, Any]:
    if commodity_code not in NAMES:
        raise InvalidLink("unknown index item")
    series = _points(db).get(commodity_code)
    if not series:
        raise Conflict("the official index has not been loaded yet")
    month = base_month.replace(day=1) if base_month else max(series)
    if month not in series:
        raise InvalidLink("the index has no figure for that month")
    before = links(db).get(str(item_id))
    db.execute(
        text(
            "INSERT INTO market_rate_links (org_id, item_id, commodity_code, base_month,"
            " base_rate_paise, updated_by) VALUES (app_current_org(), :i, :c, :m, :r, :u)"
            " ON CONFLICT (org_id, item_id) DO UPDATE SET commodity_code = :c,"
            " base_month = :m, base_rate_paise = :r, updated_by = :u, updated_at = now()"
        ),
        {"i": item_id, "c": commodity_code, "m": month, "r": base_rate_paise, "u": actor.user_id},
    )
    _audit(
        db,
        actor,
        "market_rates.link_set",
        item_id,
        before,
        {
            "commodity_code": commodity_code,
            "base_month": month.isoformat(),
            "base_rate_paise": base_rate_paise,
        },
    )
    return links(db)[str(item_id)]


def remove_link(db: Session, actor: Principal, item_id: uuid.UUID) -> None:
    before = links(db).get(str(item_id))
    if before is None:
        raise Conflict("this material is not linked to the index")
    db.execute(
        text("DELETE FROM market_rate_links WHERE org_id = app_current_org() AND item_id = :i"),
        {"i": item_id},
    )
    _audit(db, actor, "market_rates.link_removed", item_id, before, None)


def _audit(
    db: Session,
    actor: Principal,
    action: str,
    item_id: uuid.UUID,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    def plain(x: dict[str, Any] | None) -> dict[str, Any] | None:
        if x is None:
            return None
        return {
            "commodity_code": x["commodity_code"],
            "base_month": str(x["base_month"]),
            "base_rate_paise": x["base_rate_paise"],
        }

    record(
        db,
        org_id=actor.org_id,
        action=action,
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="material",
        subject_id=str(item_id),
        data={"before": plain(before), "after": plain(after)},
    )
