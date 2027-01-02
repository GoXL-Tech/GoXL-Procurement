"""Analytics & Reports (prototype screen "reports"): Management analytics and the reports.

Every figure is read, when asked for, from the module that owns it, through its public
interface; nothing here is stored. A report or figure that needs something the company
does not have (a module not licensed, or something nobody has built) says so with a reason
and is never shown as zero, which would read as "nothing happened".

Money is in paise (ex-GST unless the column says otherwise), quantities are text so the
decimals are exact. Everything is limited to the projects the person may see.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.db import remembered
from app.core.errors import NotAvailable
from app.core.principal import Principal
from app.modules.purchase_orders.public import listing as po_listing
from app.modules.purchase_orders.public import po_lines
from app.modules.quotations.public import comparison
from app.modules.reporting import readers
from app.modules.reporting.history import all_lines, guess_category
from app.modules.reporting.live import every_line
from app.modules.requisitions.public import listing as requisition_listing
from app.modules.rfq.public import listing as rfq_listing
from app.modules.vendors.public import SCORE_BANDS as BANDS
from app.modules.vendors.public import (
    opening_records,
    party_refs,
    score_band,
    score_card,
    with_opening,
)
from app.platform.projects.public import listing as project_listing
from app.platform.projects.public import sees_every_project

IST = ZoneInfo("Asia/Kolkata")
LIVE_PO = ("issued", "acknowledged", "closed")  # an order exists; cancelled does not count
OPEN_PO = ("issued", "acknowledged")
IMPORTED = "imported"  # PurchaseLine.source of an imported past purchase

NOT_BUILT = {
    "receiving": "Needs Receive Material (goods receipt): nothing records what arrived.",
    "vendor_scores": "No vendor has a purchase order or a ranked quote yet.",
    "negotiation": "Needs Negotiation & Auction, which this company does not have.",
    "ai_score": "No AI provider is approved (D24), so no quote carries an AI score.",
    "cycle_time_target": (
        "No target is recorded for requisition-to-PO time; the prototype's 15.5 days is a"
        " number in its own code, not this company's service level."
    ),
    "legacy_savings": "Imported past purchases carry no tender rate, so no saving.",
}


def _today() -> date:
    return datetime.now(IST).date()


def _rupees(paise: int | None) -> str:
    return "" if paise is None else f"{Decimal(paise) / 100:.2f}"


def _q(value: Decimal | str) -> str:
    """A quantity as text, to three decimals like every other screen."""
    return str(Decimal(value).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _round(value: Decimal) -> int:
    return int(value.to_integral_value(ROUND_HALF_UP))


class Book:
    """What one person may see, read once per request and kept for the reports."""

    def __init__(self, db: Session, actor: Principal, project_id: uuid.UUID | None) -> None:
        self.db, self.actor = db, actor
        self.projects = {
            str(p.id): p
            for p in project_listing(db, actor)
            if project_id is None or p.id == project_id
        }
        self.scoped = project_id is not None or not sees_every_project(db, actor)
        self._cache: dict[str, Any] = {}

    def _once(self, key: str, make: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = make()
        return self._cache[key]

    def code(self, project_id: str) -> str:
        p = self.projects.get(project_id)
        return p.code if p else ""

    @property
    def requisitions(self) -> list[dict[str, Any]]:
        return self._once(  # type: ignore[no-any-return]
            "reqs",
            lambda: [
                r
                for r in requisition_listing(self.db, self.actor)
                if r["project_id"] in self.projects
            ],
        )

    @property
    def rfqs(self) -> list[dict[str, Any]]:
        return self._once(  # type: ignore[no-any-return]
            "rfqs",
            lambda: [
                r for r in rfq_listing(self.db, self.actor) if r["project_id"] in self.projects
            ],
        )

    @property
    def orders(self) -> list[dict[str, Any]]:
        """Every order the person may see, each with its lines and each line's share of
        the landed (ex-GST) value, so freight is spread by basic value."""

        def make() -> list[dict[str, Any]]:
            out = []
            for po in po_listing(self.db, self.actor):
                if po["project_id"] not in self.projects:
                    continue
                lines = po_lines(self.db, uuid.UUID(po["id"]))
                basic = Decimal(po["basic_value_paise"] or 0)
                for line in lines:
                    share = Decimal(line["basic_value_paise"]) / basic if basic else Decimal(0)
                    line["landed_value_paise"] = _round(share * po["landed_value_paise"])
                out.append({**po, "lines": lines})
            return out

        return self._once("orders", make)  # type: ignore[no-any-return]

    @property
    def live_orders(self) -> list[dict[str, Any]]:
        return [po for po in self.orders if po["status"] in LIVE_PO]

    @property
    def service_committed(self) -> dict[str, int]:
        """Released service orders ex-GST, per project; empty without Service Orders."""
        return self._once(  # type: ignore[no-any-return]
            "service_committed", lambda: readers.service_committed(self.db, self.actor) or {}
        )

    @property
    def vendor_names(self) -> dict[str, str]:
        def make() -> dict[str, str]:
            try:
                refs = party_refs(self.db, self.actor.org_id)
            except NotAvailable:
                return {}
            return {str(k): v.name for k, v in refs.items()}

        return self._once("vendors", make)  # type: ignore[no-any-return]

    def vendor(self, vendor_org_id: str) -> str:
        return self.vendor_names.get(vendor_org_id, "")

    @property
    def received(self) -> dict[str, str] | None:
        return self._once(  # type: ignore[no-any-return]
            "received", lambda: readers.received(self.db, self.actor)
        )

    @property
    def deliveries(self) -> dict[str, list[dict[str, str]]] | None:
        return self._once(  # type: ignore[no-any-return]
            "deliveries", lambda: readers.deliveries(self.db, self.actor)
        )

    @property
    def vendor_scores(self) -> dict[str, dict[str, Any]]:
        """VP-1 score card per vendor with a live order or a ranked quote in view."""

        def make() -> dict[str, dict[str, Any]]:
            orders: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for po in self.orders:
                orders[po["vendor_org_id"]].append(po)
            ratios: dict[str, list[Decimal]] = defaultdict(list)
            for _rfq, cmp in _ranked_quotes(self):
                ranked = [q for q in cmp["quotes"] if q["rank"]]
                l1 = min(int(q["landed_rate_paise"]) for q in ranked)
                for q in ranked:
                    rate = int(q["landed_rate_paise"])
                    ratios[str(q["vendor_org_id"])].append(
                        Decimal(l1) / rate if rate else Decimal(1)
                    )
            today = _today()
            out = {}
            before = opening_records(self.db)
            for vid in set(orders) | set(ratios) | set(before):
                c = score_card(orders.get(vid, []), self.deliveries, ratios.get(vid), today)
                c = with_opening(c, before.get(vid))
                if c["orders"] or ratios.get(vid):
                    out[vid] = c
            return out

        return self._once("scores", make)  # type: ignore[no-any-return]

    def received_on(self, po: dict[str, Any]) -> Decimal | None:
        got = self.received
        if got is None:
            return None
        return sum(
            (Decimal(got.get(f"{po['id']}:{line['line_ref']}", "0")) for line in po["lines"]),
            Decimal(0),
        )

    @property
    def materials(self) -> dict[str, dict[str, Any]] | None:
        """Material lines of the projects in view, by line id (tender rate, approved
        quantity); None when Material Master is not there for this company."""

        def make() -> dict[str, dict[str, Any]] | None:
            out: dict[str, dict[str, Any]] = {}
            for pid in self.projects:
                lines = readers.project_materials(self.db, self.actor, uuid.UUID(pid))
                if lines is None:
                    return None
                out.update({str(line["id"]): line for line in lines})
            return out

        return self._once("materials", make)  # type: ignore[no-any-return]

    def saving(self, line: dict[str, Any]) -> int | None:
        """Tender value minus the landed value of one order line; None without a tender
        rate (or without Material Master)."""
        mats = self.materials
        if mats is None or not line.get("project_line_id"):
            return None
        tender = mats.get(line["project_line_id"], {}).get("tender_rate_paise")
        if tender is None:
            return None
        return _round(Decimal(tender) * Decimal(line["quantity"])) - int(line["landed_value_paise"])

    def po_saving(self, po: dict[str, Any]) -> int | None:
        found = [s for s in (self.saving(line) for line in po["lines"]) if s is not None]
        return sum(found) if found else None

    @property
    def legacy_by_project(self) -> dict[str, int]:
        """Imported past purchases per project code (the prototype's "legacy" figures)."""

        def make() -> dict[str, int]:
            out: dict[str, int] = defaultdict(int)
            for line in all_lines(self.db):
                if line.source == IMPORTED and line.project:
                    out[line.project] += line.amount_paise
            return out

        return self._once("legacy", make)  # type: ignore[no-any-return]

    def in_view(self, code: str | None) -> bool:
        """Imported lines carry a project code, which may not match a project in the
        suite: they count for someone who sees every project, else only for their own."""
        if not self.scoped:
            return True
        return code is not None and code in {p.code for p in self.projects.values()}

    @property
    def ordered_requisitions(self) -> dict[str, dict[str, Any]]:
        """Requisition id -> its live purchase order (through the RFQ)."""

        def make() -> dict[str, dict[str, Any]]:
            by_rfq = {po["rfq_id"]: po for po in self.live_orders}
            return {r["requisition_id"]: by_rfq[r["id"]] for r in self.rfqs if r["id"] in by_rfq}

        return self._once("ordered", make)  # type: ignore[no-any-return]

    def comparison(self, rfq_id: str) -> dict[str, Any] | None:
        def make() -> dict[str, Any] | None:
            try:
                return comparison(self.db, self.actor, uuid.UUID(rfq_id))
            except NotAvailable:
                return None

        return self._once(f"cmp:{rfq_id}", make)  # type: ignore[no-any-return]


def book(db: Session, actor: Principal, project_id: uuid.UUID | None) -> Book:
    """The one book of this request: the figures and the charts read the same records once."""
    return remembered(
        db, ("reports.book", actor.user_id, project_id), lambda: Book(db, actor, project_id)
    )


# -- the reports (prototype REP, in its order) ------------------------------------------


def _col(key: str, label: str, kind: str = "text") -> dict[str, str]:
    return {"key": key, "label": label, "kind": kind}


def _project_wise(b: Book) -> dict[str, Any]:
    rows = []
    for pid, p in sorted(b.projects.items(), key=lambda kv: kv[1].code):
        pos = [po for po in b.live_orders if po["project_id"] == pid]
        savings = [s for s in (b.po_saving(po) for po in pos) if s is not None]
        rows.append(
            {
                "project": p.code,
                "requisitions": sum(1 for r in b.requisitions if r["project_id"] == pid),
                "rfqs": sum(1 for r in b.rfqs if r["project_id"] == pid),
                "pos": len(pos),
                "committed_paise": sum(po["landed_value_paise"] for po in pos)
                + b.service_committed.get(pid, 0),
                "legacy_committed_paise": b.legacy_by_project.get(p.code, 0),
                "savings_paise": sum(savings) if savings else None,
            }
        )
    cols = [
        _col("project", "Project"),
        _col("requisitions", "Requisitions", "int"),
        _col("rfqs", "RFQs", "int"),
        _col("pos", "POs (live)", "int"),
        _col("committed_paise", "Committed (live, ex-GST)", "paise"),
        _col("legacy_committed_paise", "Legacy committed (imported)", "paise"),
        _col("savings_paise", "Savings vs tender (live)", "paise"),
    ]
    return {"columns": cols, "rows": rows}


def _ranked_quotes(b: Book) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    out = []
    for rfq in b.rfqs:
        cmp = b.comparison(rfq["id"])
        if cmp is not None and any(q["rank"] for q in cmp["quotes"]):
            out.append((rfq, cmp))
    return out


def _vendor_comparison(b: Book) -> dict[str, Any]:
    rows = []
    for rfq, cmp in _ranked_quotes(b):
        tender = cmp["references"]["tender_rate_paise"]
        for q in cmp["quotes"]:
            if not q["rank"]:
                continue
            rate = int(q["landed_rate_paise"])
            rows.append(
                {
                    "rfq": rfq["number"],
                    "item": rfq["description"],
                    "vendor": b.vendor(str(q["vendor_org_id"])),
                    "rank": f"L{q['rank']}",
                    "landed_rate_paise": rate,
                    "vs_tender_bp": (
                        _round(Decimal(rate - tender) * 10000 / tender) if tender else None
                    ),
                    "delivery_days": q["delivery_days"],
                    "compliance": q["technical_compliance"],
                }
            )
    cols = [
        _col("rfq", "RFQ"),
        _col("item", "Item"),
        _col("vendor", "Vendor"),
        _col("rank", "Rank"),
        _col("landed_rate_paise", "Landed rate", "paise"),
        _col("vs_tender_bp", "vs Tender", "bp"),
        _col("delivery_days", "Delivery (d)", "int"),
        _col("compliance", "Compliance"),
    ]
    return {"columns": cols, "rows": rows, "not_shown": {"ai_score": NOT_BUILT["ai_score"]}}


def _l1_l2_l3(b: Book) -> dict[str, Any]:
    rows = []
    for rfq, cmp in _ranked_quotes(b):
        live = sorted((q for q in cmp["quotes"] if q["rank"]), key=lambda q: q["rank"])
        if len(live) < 2:
            continue  # as the prototype: a lone quote is not a comparison
        row: dict[str, Any] = {"rfq": rfq["number"], "item": rfq["description"]}
        for k in range(3):
            q = live[k] if k < len(live) else None
            row[f"l{k + 1}"] = (
                f"{b.vendor(str(q['vendor_org_id']))} @ {_rupees(int(q['landed_rate_paise']))}"
                if q
                else ""
            )
        rows.append(row)
    cols = [
        _col("rfq", "RFQ"),
        _col("item", "Item"),
        _col("l1", "L1"),
        _col("l2", "L2"),
        _col("l3", "L3"),
    ]
    return {
        "columns": cols,
        "rows": rows,
        "not_shown": {"ai_recommended": NOT_BUILT["ai_score"]},
    }


def _po_register(b: Book) -> dict[str, Any]:
    rows = [
        {
            "po": po["number"],
            "date": po["issued_at"][:10],
            "vendor": b.vendor(po["vendor_org_id"]),
            "item": "; ".join(line["description"] for line in po["lines"]),
            "qty": _q(sum((Decimal(line["quantity"]) for line in po["lines"]), Decimal(0))),
            "rate_paise": po["lines"][0]["basic_rate_paise"] if len(po["lines"]) == 1 else None,
            "total_paise": po["total_paise"],
            "delivery_due": po["delivery_due"],
            "status": po["status"],
        }
        for po in sorted(b.orders, key=lambda po: po["issued_at"], reverse=True)
    ]
    cols = [
        _col("po", "PO"),
        _col("date", "Date", "date"),
        _col("vendor", "Vendor"),
        _col("item", "Item"),
        _col("qty", "Qty", "qty"),
        _col("rate_paise", "Rate", "paise"),
        _col("total_paise", "Value (incl. GST)", "paise"),
        _col("delivery_due", "Delivery due", "date"),
        _col("status", "Status"),
    ]
    return {"columns": cols, "rows": rows}


def _material_consumption(b: Book) -> dict[str, Any] | str:
    mats = b.materials
    if mats is None:
        return "Needs Material Master (approved quantities per project)."
    ordered: dict[str, Decimal] = defaultdict(Decimal)
    received: dict[str, Decimal] = defaultdict(Decimal)
    got = b.received or {}
    for po in b.live_orders:
        for line in po["lines"]:
            lid = line.get("project_line_id")
            if lid:
                ordered[lid] += Decimal(line["quantity"])
                received[lid] += Decimal(got.get(f"{po['id']}:{line['line_ref']}", "0"))
    rows = []
    for lid, m in mats.items():
        approved = Decimal(m["approved_qty"]) if m.get("approved_qty") is not None else None
        rows.append(
            {
                "project": b.code(str(m["project_id"])),
                "item": m["item_code"],
                "description": m["description"],
                "uom": m["uom"],
                "approved": None if approved is None else _q(approved),
                "ordered": _q(ordered[lid]),
                "received": None if b.received is None else _q(received[lid]),
                "pending": None if approved is None else _q(approved - ordered[lid]),
            }
        )
    rows.sort(key=lambda r: (r["project"], r["item"]))
    cols = [
        _col("project", "Project"),
        _col("item", "Item"),
        _col("description", "Description"),
        _col("uom", "UoM"),
        _col("approved", "Approved", "qty"),
        _col("ordered", "Ordered", "qty"),
        _col("received", "Received (GRN)", "qty"),
        _col("pending", "Pending to order", "qty"),
    ]
    return {"columns": cols, "rows": rows}


def _budget_variance(b: Book) -> dict[str, Any] | str:
    plans = readers.capex_plans(b.db, b.actor)
    if plans is None:
        return "Needs Project & CAPEX Setup (the approved CAPEX of each project)."
    by_project = {p["project_id"]: p for p in plans}
    rows = []
    for pid, p in sorted(b.projects.items(), key=lambda kv: kv[1].code):
        plan = by_project.get(pid)
        if plan is None:
            continue
        committed = sum(po["landed_value_paise"] for po in b.live_orders if po["project_id"] == pid)
        committed += b.service_committed.get(pid, 0)
        committed += b.legacy_by_project.get(p.code, 0)
        capex = plan["capex_budget_paise"]
        rows.append(
            {
                "project": p.code,
                "tender_paise": plan["tender_value_paise"],
                "capex_paise": capex,
                "committed_paise": committed,
                "remaining_paise": None if capex is None else capex - committed,
                "utilisation_bp": _round(Decimal(committed) * 10000 / capex) if capex else None,
            }
        )
    cols = [
        _col("project", "Project"),
        _col("tender_paise", "Tender estimate", "paise"),
        _col("capex_paise", "Approved CAPEX", "paise"),
        _col("committed_paise", "Committed (live + imported)", "paise"),
        _col("remaining_paise", "Remaining", "paise"),
        _col("utilisation_bp", "Utilisation", "bp"),
    ]
    return {"columns": cols, "rows": rows}


def _savings(b: Book) -> dict[str, Any] | str:
    if b.materials is None:
        return "Needs Material Master (the tender rate of each material on a project)."
    rows = []
    for po in b.live_orders:
        for line in po["lines"]:
            qty = Decimal(line["quantity"])
            tender = (
                b.materials.get(line["project_line_id"] or "", {}).get("tender_rate_paise")
                if line.get("project_line_id")
                else None
            )
            rows.append(
                {
                    "po": po["number"],
                    "item": line["description"],
                    "qty": _q(qty),
                    "tender_rate_paise": tender,
                    "landed_rate_paise": _round(Decimal(line["landed_value_paise"]) / qty),
                    "saving_paise": b.saving(line),
                }
            )
    cols = [
        _col("po", "PO"),
        _col("item", "Item"),
        _col("qty", "Qty", "qty"),
        _col("tender_rate_paise", "Tender rate", "paise"),
        _col("landed_rate_paise", "Landed PO rate", "paise"),
        _col("saving_paise", "Saving", "paise"),
    ]
    return {"columns": cols, "rows": rows}


def _pending_procurement(b: Book) -> dict[str, Any]:
    ordered = b.ordered_requisitions
    rows = [
        {
            "requisition": r["number"],
            "project": b.code(r["project_id"]),
            "item": r["description"],
            "qty": _q(r["quantity"]),
            "uom": r["uom"],
            "need_by": r["required_by"],
            "priority": r["priority"],
            "status": r["status"],
        }
        for r in b.requisitions
        if r["id"] not in ordered and r["status"] not in ("rejected", "withdrawn")
    ]
    cols = [
        _col("requisition", "Requisition"),
        _col("project", "Project"),
        _col("item", "Item"),
        _col("qty", "Qty", "qty"),
        _col("uom", "UoM"),
        _col("need_by", "Need by", "date"),
        _col("priority", "Priority"),
        _col("status", "Status"),
    ]
    return {"columns": cols, "rows": rows}


def _vendor_performance(b: Book) -> dict[str, Any]:
    rows = [
        {"vendor": b.vendor(vid), **card}
        for vid, card in b.vendor_scores.items()
        if card["orders"]  # prototype: "vendors with order history"
    ]
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0), r["vendor"]))
    cols = [
        _col("vendor", "Vendor"),
        _col("orders", "POs", "int"),
        _col("score", "Score", "int"),
        _col("price_pct", "Price"),
        _col("on_time_pct", "On-time %"),
        _col("quality_pct", "Quality %"),
        _col("terms_pct", "Terms"),
    ]
    out: dict[str, Any] = {"columns": cols, "rows": rows}
    if b.deliveries is None:
        out["not_shown"] = {
            "on_time_pct": NOT_BUILT["receiving"],
            "quality_pct": NOT_BUILT["receiving"],
        }
    return out


def _delivery_delay(b: Book) -> dict[str, Any]:
    today = _today()
    rows = []
    for po in b.orders:
        due = date.fromisoformat(po["delivery_due"])
        if po["status"] not in OPEN_PO or due >= today:
            continue
        ordered = sum((Decimal(line["quantity"]) for line in po["lines"]), Decimal(0))
        got = b.received_on(po)
        rows.append(
            {
                "po": po["number"],
                "vendor": b.vendor(po["vendor_org_id"]),
                "item": "; ".join(line["description"] for line in po["lines"]),
                "due": po["delivery_due"],
                "days_late": (today - due).days,
                "pending_qty": None if got is None else _q(ordered - got),
            }
        )
    rows.sort(key=lambda r: -int(r["days_late"]))
    cols = [
        _col("po", "PO"),
        _col("vendor", "Vendor"),
        _col("item", "Item"),
        _col("due", "Due", "date"),
        _col("days_late", "Days late", "int"),
        _col("pending_qty", "Pending qty", "qty"),
    ]
    return {"columns": cols, "rows": rows}


def _bulk_utilisation(b: Book) -> dict[str, Any] | str:
    rows = readers.bulk_utilisation(b.db, b.actor)
    if rows is None:
        return "Bulk Orders & Call-offs is not part of this company's licence."
    out = [
        {
            "bulk_order": r["bulk_order_number"],
            "item": r["item"],
            "vendor": r["vendor"],
            "site": r["site"],
            "allocated": r["allocated"],
            "called_off": r["called_off"],
            "balance": r["balance"],
            "rate_paise": r["rate_paise"],
            "discount_bp": r["discount_bp"],
            "status": r["status"].replace("_", " "),
        }
        for r in rows
        # one project chosen: only its sites (the unassigned pool belongs to no project)
        if not b.scoped or r["project_id"] in b.projects
    ]
    cols = [
        _col("bulk_order", "Bulk order"),
        _col("item", "Item"),
        _col("vendor", "Vendor"),
        _col("site", "Site"),
        _col("allocated", "Allocated", "qty"),
        _col("called_off", "Called off", "qty"),
        _col("balance", "Site balance", "qty"),
        _col("rate_paise", "Bulk rate", "paise"),
        _col("discount_bp", "Discount %", "bp"),
        _col("status", "Status"),
    ]
    return {"columns": cols, "rows": out}


Builder = Callable[[Book], "dict[str, Any] | str"]

REPORTS: dict[str, tuple[str, str, Builder | None]] = {
    "project_wise": (
        "Project-wise procurement report",
        "Requisitions, RFQs, POs and committed value per project",
        _project_wise,
    ),
    "vendor_comparison": (
        "Vendor comparison report",
        "All quotations compared per RFQ",
        _vendor_comparison,
    ),
    "l1_l2_l3": ("L1 / L2 / L3 report", "Lowest three landed bids per RFQ", _l1_l2_l3),
    "po_register": ("Purchase order register", "All POs with value and status", _po_register),
    "material_consumption": (
        "Material consumption report",
        "Approved vs ordered vs received quantity per item",
        _material_consumption,
    ),
    "budget_variance": (
        "Budget variance report",
        "CAPEX vs committed value per project",
        _budget_variance,
    ),
    "savings": ("Savings report", "Saving vs tender rate for each live PO", _savings),
    "vendor_performance": (
        "Vendor performance report",
        "Score card for vendors with order history",
        _vendor_performance,
    ),
    "pending_procurement": (
        "Pending procurement report",
        "Requisitions not yet at PO stage",
        _pending_procurement,
    ),
    "bulk_utilisation": (
        "Bulk order utilisation report",
        "Bulk orders: released vs balance and savings",
        _bulk_utilisation,
    ),
    "delivery_delay": (
        "Delivery delay report",
        "Open POs past their delivery date",
        _delivery_delay,
    ),
}


def catalogue() -> list[dict[str, Any]]:
    """The Reports tab's cards, with the ones that cannot be produced marked."""
    return [
        {
            "id": key,
            "title": title,
            "description": desc,
            "available": fn is not None,
            "reason": None if fn is not None else NOT_BUILT[key],
        }
        for key, (title, desc, fn) in REPORTS.items()
    ]


def report(
    db: Session, actor: Principal, key: str, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    title, desc, fn = REPORTS[key]
    head = {
        "id": key,
        "title": title,
        "description": desc,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "scope": "one project" if project_id else "all projects you may see",
    }
    if fn is None:
        return {**head, "available": False, "reason": NOT_BUILT[key], "columns": [], "rows": None}
    built = fn(Book(db, actor, project_id))
    if isinstance(built, str):
        return {**head, "available": False, "reason": built, "columns": [], "rows": None}
    return {**head, "available": True, "reason": None, **built}


def _cell(value: Any, kind: str) -> str:
    if value is None:
        return ""
    if kind == "paise":
        return _rupees(int(value))
    if kind == "bp":
        return f"{Decimal(value) / 100:.1f}%"
    text = str(value)
    # A cell a spreadsheet would run as a formula (numbers are left alone).
    if kind == "text" and text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def to_csv(data: dict[str, Any]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    cols = data["columns"]
    w.writerow([c["label"] for c in cols])
    for row in data["rows"] or []:
        w.writerow([_cell(row.get(c["key"]), c["kind"]) for c in cols])
    return out.getvalue()


# -- Management analytics tab -----------------------------------------------------------

FUNNEL = (
    "submitted",
    "rfq_issued",
    "quotes_received",
    "negotiation",
    "pending_approval",
    "po_issued",
    "delivered",
)


def _stage(b: Book, req: dict[str, Any], rfq_of: dict[str, dict[str, Any]]) -> str | None:
    if req["status"] in ("draft", "rejected", "withdrawn"):
        return None
    po = b.ordered_requisitions.get(req["id"])
    if po is not None:
        got = b.received_on(po)
        ordered = sum((Decimal(line["quantity"]) for line in po["lines"]), Decimal(0))
        return "delivered" if got is not None and got >= ordered else "po_issued"
    rfq = rfq_of.get(req["id"])
    if rfq is None:
        return "submitted"
    cmp = b.comparison(rfq["id"])
    award = (cmp or {}).get("award")
    if award and award["status"] == "pending_approval":
        return "pending_approval"
    if readers.in_negotiation(b.db, b.actor, rfq["id"]):
        return "negotiation"
    if cmp and cmp["counts"]["quotes"]:
        return "quotes_received"
    return "rfq_issued"


def analytics(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    b = book(db, actor, project_id)
    live = sum(po["landed_value_paise"] for po in b.live_orders)
    legacy = sum(v for code, v in b.legacy_by_project.items() if b.in_view(code))
    total = live + legacy

    savings_by_project: list[dict[str, Any]] = []
    known: list[int] = []
    for pid, p in sorted(b.projects.items(), key=lambda kv: kv[1].code):
        found = [
            s
            for s in (b.po_saving(po) for po in b.live_orders if po["project_id"] == pid)
            if s is not None
        ]
        live_saving = sum(found) if found else None
        if live_saving is not None:
            known.append(live_saving)
        savings_by_project.append(
            {"project": p.code, "live_paise": live_saving, "legacy_paise": None}
        )
    savings = sum(known) if known else None

    # VP-1: on-time % over every order that counts, and how many vendors fall in each band.
    cards = b.vendor_scores
    counted = sum(c["orders_counted_for_delivery"] for c in cards.values())
    on_time_pct = (
        str(
            (Decimal(sum(c["orders_on_time"] for c in cards.values())) * 100 / counted).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
        )
        if counted
        else None
    )
    on_time_note = (
        NOT_BUILT["receiving"]
        if b.deliveries is None
        else None
        if counted
        else "No order has reached its due date or been fully received yet."
    )
    scored = [c["score"] for c in cards.values() if c["score"] is not None]
    distribution = (
        [
            {"band": label, "vendors": sum(1 for s in scored if score_band(s) == label)}
            for _floor, label in reversed(BANDS)
        ]
        if scored
        else None
    )

    # Requisition -> PO time, for requisitions that have reached a purchase order.
    days = []
    by_id = {r["id"]: r for r in b.requisitions}
    for req_id, po in b.ordered_requisitions.items():
        req = by_id.get(req_id)
        if req is not None:
            start = datetime.fromisoformat(req["created_at"])
            days.append((datetime.fromisoformat(po["issued_at"]) - start).total_seconds() / 86400)

    rfq_of = {}
    for rfq in sorted(b.rfqs, key=lambda r: r["created_at"]):
        if rfq["status"] != "cancelled" and rfq["requisition_id"]:
            rfq_of[rfq["requisition_id"]] = rfq
    funnel: dict[str, int] = dict.fromkeys(FUNNEL, 0)
    for req in b.requisitions:
        stage = _stage(b, req, rfq_of)
        if stage is not None:
            funnel[stage] += 1

    by_category: dict[str, int] = defaultdict(int)
    for line in every_line(db):
        if b.in_view(line.project):
            by_category[line.category] += line.amount_paise
    top = sorted(by_category.items(), key=lambda kv: -kv[1])[:8]

    return {
        "kpis": {
            "total_procurement_value_paise": total,
            "live_committed_paise": live,
            "imported_committed_paise": legacy,
            "savings_vs_tender_paise": savings,
            "savings_bp_of_value": (
                _round(Decimal(savings) * 10000 / total) if savings is not None and total else None
            ),
            "avg_cycle_days": round(sum(days) / len(days), 1) if days else None,
            "cycle_orders_counted": len(days),
            "cycle_target_days": None,
            "vendor_on_time_pct": on_time_pct,
        },
        "savings_by_project": savings_by_project,
        "funnel": [{"stage": s, "requisitions": funnel[s]} for s in FUNNEL],
        "committed_by_category": [{"category": k, "value_paise": v} for k, v in top],
        "vendor_score_distribution": distribution,
        "not_available": {
            "cycle_target_days": NOT_BUILT["cycle_time_target"],
            **({"vendor_on_time_pct": on_time_note} if on_time_note else {}),
            **(
                {"vendor_score_distribution": NOT_BUILT["vendor_scores"]}
                if distribution is None
                else {}
            ),
            "legacy_savings": NOT_BUILT["legacy_savings"],
            **(
                {}
                if readers.negotiation_wired(b.db, b.actor)
                else {"negotiation_stage": NOT_BUILT["negotiation"]}
            ),
            **(
                {"savings_vs_tender_paise": "Needs Material Master (tender rates)."}
                if b.materials is None
                else {}
            ),
        },
    }


# -- Past Data & Forecast: live-project BOQ balance -------------------------------------


def boq_balance(db: Session, actor: Principal) -> dict[tuple[str, str], Decimal] | None:
    """Approved minus ordered quantity on the **active** projects the person may see, per
    (category, unit) - the forecast's "Live-project BOQ balance" (prototype: approved less
    already ordered, summed over the category's items). The category is guessed from the
    material's description, as for imported lines and purchase orders, so the two columns
    speak of the same thing. None without Material Master."""
    b = Book(db, actor, None)
    mats = b.materials
    if mats is None:
        return None
    ordered: dict[str, Decimal] = defaultdict(Decimal)
    for po in b.live_orders:
        for line in po["lines"]:
            if line.get("project_line_id"):
                ordered[line["project_line_id"]] += Decimal(line["quantity"])
    out: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for lid, m in mats.items():
        project = b.projects.get(str(m["project_id"]))
        if project is None or project.status != "active" or m.get("approved_qty") is None:
            continue
        key = (guess_category(m["description"]), str(m["uom"]).strip().lower())
        out[key] += Decimal(m["approved_qty"]) - ordered[lid]
    return {k: Decimal(_q(v)) for k, v in out.items()}
