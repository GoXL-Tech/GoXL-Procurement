"""The three Dashboard charts that need more than one module's records: L1 / L2 / L3 prices
against the tender rate, the best vendors, and the days each buying stage takes.

They read the same `Book` as Analytics & Reports, so a figure here is the figure there. Each
chart needs the permission of the screen it comes from; without it, it is left out.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.reporting import readers
from app.modules.reporting.reports import Book, _ranked_quotes, book

PRICED = 6  # the newest RFQs in the price chart, in the order of their numbers
VENDORS = 8
CYCLE = (
    "requisition_approval",
    "vendor_identification",
    "rfq_distribution",
    "quotation_collection",
    "comparative_statement",
    "negotiation",
    "po_approval",
)
SEE_ALL = "reporting.reports.view"


def dashboard_charts(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID | None = None,
    rfq_ids: set[str] | None = None,
) -> dict[str, Any]:
    """`rfq_ids` narrows the price and cycle charts, for the Dashboard's category filter."""
    b = book(db, actor, project_id)
    may = actor.permissions
    out: dict[str, Any] = {}
    if may & {SEE_ALL, "quotations.view", "quotations.view_all"}:
        out["price_distribution"] = _prices(b, rfq_ids)
        out["cycle_time"] = _cycle(b, rfq_ids)
    if may & {SEE_ALL, "vendors.view"}:
        out["top_vendors"] = _top_vendors(b)
    return {name: rows for name, rows in out.items() if rows}


def _in(rfq: dict[str, Any], rfq_ids: set[str] | None) -> bool:
    return rfq_ids is None or rfq["id"] in rfq_ids


def _number(ranked: tuple[dict[str, Any], dict[str, Any]]) -> str:
    return str(ranked[0]["number"])


def _prices(b: Book, rfq_ids: set[str] | None) -> list[dict[str, Any]]:
    """Each rank's landed rate as a share of the tender rate. An RFQ with fewer than
    three quotes, or with no tender rate, has nothing to compare."""
    rows = []
    wants = {r["id"]: r for r in b.requisitions}
    for rfq, cmp in sorted(_ranked_quotes(b), key=_number, reverse=True):
        tender = cmp["references"]["tender_rate_paise"]
        ranked = sorted((q for q in cmp["quotes"] if q["rank"]), key=lambda q: q["rank"])
        if not tender or len(ranked) < 3 or not _in(rfq, rfq_ids):
            continue
        shares = [round(int(q["landed_rate_paise"]) * 10_000 / tender) for q in ranked[:3]]
        rows.append(
            {
                "rfq_id": rfq["id"],
                "rfq": rfq["number"],
                "item": rfq["description"],
                "item_id": wants.get(rfq["requisition_id"] or "", {}).get("item_id"),
                "share_of_tender_bp": shares,
            }
        )
        if len(rows) == PRICED:
            break
    return rows[::-1]


def _top_vendors(b: Book) -> list[dict[str, Any]]:
    cards = [
        (vid, c) for vid, c in b.vendor_scores.items() if c["orders"] and c["score"] is not None
    ]
    cards.sort(key=lambda x: (-x[1]["score"], b.vendor(x[0])))
    return [
        {
            "vendor_org_id": vid,
            "name": b.vendor(vid),
            "score": int(c["score"]),
            "on_time_pct": None if c["on_time_pct"] is None else round(float(c["on_time_pct"])),
        }
        for vid, c in cards[:VENDORS]
    ]


def _when(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _cycle(b: Book, rfq_ids: set[str] | None) -> list[dict[str, Any]]:
    """Average days in each stage, over the records that have passed it. The dates are the
    ones the system wrote down; a stage nothing has passed has no figure."""
    days: dict[str, list[float]] = {stage: [] for stage in CYCLE}

    def add(stage: str, start: Any, end: Any) -> None:
        begun, ended = _when(start), _when(end)
        if begun is not None and ended is not None and ended >= begun:
            days[stage].append((ended - begun).total_seconds() / 86_400)

    requisitions = {r["id"]: r for r in b.requisitions}
    talks = readers.negotiation_dates(b.db, b.actor)
    orders = {po["rfq_id"]: po for po in b.live_orders if po["rfq_id"]}
    seen: set[str] = set()
    for rfq in b.rfqs:
        if not _in(rfq, rfq_ids):
            continue
        req = requisitions.get(rfq["requisition_id"] or "")
        if req is not None:
            if req["id"] not in seen:
                add("requisition_approval", req["created_at"], req["decided_at"])
                seen.add(req["id"])
            add("vendor_identification", req["decided_at"], rfq["created_at"])
        add("rfq_distribution", rfq["created_at"], rfq["released_at"])
        cmp = b.comparison(rfq["id"])
        quotes = [_when(q["submitted_at"]) for q in (cmp or {}).get("quotes", ())]
        last = max((q for q in quotes if q is not None), default=None)
        add("quotation_collection", rfq["released_at"], last)
        begun, ended = talks.get(rfq["id"], (None, None))
        decided = ((cmp or {}).get("award") or {}).get("decided_at")
        add("comparative_statement", last, begun or decided)
        add("negotiation", begun, ended)
        po = orders.get(rfq["id"])
        if po is not None:
            add("po_approval", decided, po["issued_at"])
    averages = [
        {
            "stage": stage,
            "days": round(sum(found) / len(found), 1) if found else None,
            "counted": len(found),
        }
        for stage, found in days.items()
    ]
    return averages if any(row["counted"] for row in averages) else []
