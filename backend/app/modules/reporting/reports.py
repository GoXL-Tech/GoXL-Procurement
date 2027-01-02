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
from collections import Counter, defaultdict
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
from app.modules.quotations.public import award_statuses, comparison, quoted_vendors
from app.modules.reporting import readers
from app.modules.reporting.history import all_lines, guess_category
from app.modules.reporting.live import every_line
from app.modules.requisitions.public import listing as requisition_listing
from app.modules.rfq.public import listing as rfq_listing
from app.modules.rfq.public import vendors_of as invited_vendors
from app.modules.vendors.public import SCORE_BANDS as BANDS
from app.modules.vendors.public import (
    PartyRef,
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
ESTABLISHED = 10  # a vendor with more orders than this has a delivery record to average
TOP_CATEGORIES = 8
IMPORTED = "imported"  # PurchaseLine.source of an imported past purchase

NOT_BUILT = {
    "receiving": "Needs Receive Material (goods receipt): nothing records what arrived.",
    "vendor_scores": "No vendor has a purchase order or a ranked quote yet.",
    "negotiation": "Needs Negotiation & Auction, which this company does not have.",
    "ai_score": "Comes with the AI Quotation Comparison; quotes carry no AI score yet.",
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


def _words(status: str) -> str:
    """'part_delivered' -> 'Part Delivered', for a status in a table or a spreadsheet."""
    return status.replace("_", " ").title().replace("Rfq", "RFQ").replace("Po ", "PO ")


def _round(value: Decimal) -> int:
    return int(value.to_integral_value(ROUND_HALF_UP))


def _tenth(value: Decimal) -> int:
    """Basis points to the nearest tenth of a percent, as these two reports print it."""
    return _round(value / 10) * 10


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
    def vendors(self) -> dict[str, PartyRef]:
        def make() -> dict[str, PartyRef]:
            try:
                refs = party_refs(self.db, self.actor.org_id)
            except NotAvailable:
                return {}
            return {str(k): v for k, v in refs.items()}

        return self._once("vendors", make)  # type: ignore[no-any-return]

    def vendor(self, vendor_org_id: str) -> str:
        found = self.vendors.get(vendor_org_id)
        return found.name if found else ""

    def approved(self, vendor_org_id: str) -> bool:
        found = self.vendors.get(vendor_org_id)
        return found is not None and found.status == "approved"

    # -- what things are called -------------------------------------------------------

    @property
    def items(self) -> dict[str, dict[str, str | None]]:
        return self._once(  # type: ignore[no-any-return]
            "items", lambda: readers.items(self.db, self.actor)
        )

    def item_of_line(self, line: dict[str, Any]) -> str:
        """An order line's material code; its description when it is not from the catalogue."""
        known = (self.materials or {}).get(line.get("project_line_id") or "", {})
        return str(known.get("item_code") or line["description"])

    def items_of_order(self, po: dict[str, Any]) -> str:
        return "; ".join(self.item_of_line(line) for line in po["lines"])

    def item_of_requisition(self, r: dict[str, Any]) -> str:
        return str(self.items.get(r["item_id"] or "", {}).get("code") or r["description"])

    def item_of_rfq(self, rfq: dict[str, Any]) -> str:
        asked = self._once("req_by_id", lambda: {r["id"]: r for r in self.requisitions})
        found = asked.get(rfq["requisition_id"])
        return self.item_of_requisition(found) if found else str(rfq["description"])

    def category_of_line(self, line: dict[str, Any]) -> str:
        known = (self.materials or {}).get(line.get("project_line_id") or "", {})
        found = self.items.get(str(known.get("item_id")), {}).get("category")
        return str(found or guess_category(line["description"]))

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

    def delivery_status(self, po: dict[str, Any]) -> str:
        """Where the order is: its own status, or how much of it has arrived."""
        got = self.received_on(po)
        if po["status"] not in OPEN_PO or not got:
            # as the prototype: an accepted order is still an issued one
            return "issued" if po["status"] == "acknowledged" else str(po["status"])
        ordered = sum((Decimal(line["quantity"]) for line in po["lines"]), Decimal(0))
        return "delivered" if got >= ordered else "part_delivered"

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

    @property
    def openings(self) -> dict[str, dict[str, Any]]:
        """What each project had bought before this system was used, by project id."""
        return self._once(  # type: ignore[no-any-return]
            "openings", lambda: readers.openings(self.db, self.actor)
        )

    def before(self, project_id: str) -> int:
        """Bought before this system was used: the figure given for the project, else its
        imported past purchases."""
        given = self.openings.get(project_id)
        if given is not None:
            return int(given["committed_paise"])
        return self.legacy_by_project.get(self.code(project_id), 0)

    @property
    def before_total(self) -> int:
        """`before` over the projects in view. Imported purchases of projects that are not
        in the suite count only while no project has a figure of its own."""
        total = sum(self.before(pid) for pid in self.projects)
        if not self.openings:
            known = {p.code for p in self.projects.values()}
            total += sum(
                v for c, v in self.legacy_by_project.items() if c not in known and self.in_view(c)
            )
        return total

    @property
    def called_off(self) -> dict[str, str]:
        """Requisitions answered from a bulk order -> the purchase order, "" until issued."""
        return self._once(  # type: ignore[no-any-return]
            "called_off",
            lambda: readers.called_off(
                self.db, self.actor, [uuid.UUID(r["id"]) for r in self.requisitions]
            ),
        )

    def in_view(self, code: str | None) -> bool:
        """Imported lines carry a project code, which may not match a project in the
        suite: they count for someone who sees every project, else only for their own."""
        if not self.scoped:
            return True
        return code is not None and code in {p.code for p in self.projects.values()}

    @property
    def ordered_requisitions(self) -> dict[str, dict[str, Any]]:
        """Requisition id -> its live purchase order, through its RFQ or a bulk order."""

        def make() -> dict[str, dict[str, Any]]:
            by_rfq = {po["rfq_id"]: po for po in self.live_orders if po["rfq_id"]}
            by_id = {po["id"]: po for po in self.live_orders}
            through_rfq = {
                r["requisition_id"]: by_rfq[r["id"]] for r in self.rfqs if r["id"] in by_rfq
            }
            bulk = {req: by_id[po] for req, po in self.called_off.items() if po in by_id}
            return {**through_rfq, **bulk}

        return self._once("ordered", make)  # type: ignore[no-any-return]

    @property
    def ordered_before(self) -> dict[str, dict[str, Any]]:
        """Per material line: what was ordered before this system was used."""
        return self._once(  # type: ignore[no-any-return]
            "ordered_before", lambda: readers.material_openings(self.db, self.actor)
        )

    @property
    def stages(self) -> dict[str, str]:
        return self._once("stages", lambda: _stages(self))  # type: ignore[no-any-return]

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


def _services_column(b: Book) -> list[dict[str, str]]:
    """Work orders are counted beside the purchase orders, for a company that has any."""
    return [_col("services_paise", "Service orders", "paise")] if b.service_committed else []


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
                "committed_paise": sum(po["landed_value_paise"] for po in pos),
                "legacy_committed_paise": b.before(pid),
                "savings_paise": sum(savings) if savings else None,
                "services_paise": b.service_committed.get(pid, 0),
            }
        )
    cols = [
        _col("project", "Project"),
        _col("requisitions", "Requisitions", "int"),
        _col("rfqs", "RFQs", "int"),
        _col("pos", "POs (live)", "int"),
        _col("committed_paise", "Committed (live, ex-GST)", "paise"),
        _col("legacy_committed_paise", "Legacy committed", "paise"),
        _col("savings_paise", "Savings (live)", "paise"),
        *_services_column(b),
    ]
    return {"columns": cols, "rows": rows}


def _ranked_quotes(b: Book) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    out = []
    for rfq in b.rfqs:
        cmp = b.comparison(rfq["id"])
        # as the prototype: a lone quote is not a comparison
        if cmp is not None and sum(1 for q in cmp["quotes"] if q["rank"]) > 1:
            out.append((rfq, cmp))
    return sorted(out, key=lambda x: str(x[0]["number"]))


COMPLIANCE = {"compliant": "Full", "deviation": "Partial", "non_compliant": "Non-compliant"}


def _vendor_comparison(b: Book) -> dict[str, Any]:
    rows = []
    for rfq, cmp in _ranked_quotes(b):
        tender = cmp["references"]["tender_rate_paise"]
        for q in sorted((q for q in cmp["quotes"] if q["rank"]), key=lambda q: q["rank"]):
            rate = int(q["landed_rate_paise"])
            rows.append(
                {
                    "rfq": rfq["number"],
                    "item": b.item_of_rfq(rfq),
                    "vendor": b.vendor(str(q["vendor_org_id"])),
                    "rank": f"L{q['rank']}",
                    "landed_rate_paise": rate,
                    "vs_tender_bp": (
                        _tenth(Decimal(rate - tender) * 10000 / tender) if tender else None
                    ),
                    "delivery_days": q["delivery_days"],
                    "compliance": COMPLIANCE.get(q["technical_compliance"], ""),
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


def _grouped(paise: int) -> str:
    """Whole rupees the Indian way: 1092333 -> '₹10,92,333'."""
    digits = str(_round(Decimal(paise) / 100))
    head, tail = digits[:-3], digits[-3:]
    pairs = [head[max(0, i - 2) : i] for i in range(len(head), 0, -2)][::-1]
    return "₹" + ",".join([*pairs, tail])


def _l1_l2_l3(b: Book) -> dict[str, Any]:
    rows = []
    for rfq, cmp in _ranked_quotes(b):
        live = sorted((q for q in cmp["quotes"] if q["rank"]), key=lambda q: q["rank"])
        row: dict[str, Any] = {"rfq": rfq["number"], "item": b.item_of_rfq(rfq)}
        for k in range(3):
            q = live[k] if k < len(live) else None
            row[f"l{k + 1}"] = (
                f"{b.vendor(str(q['vendor_org_id']))} @ {_grouped(int(q['landed_rate_paise']))}"
                if q
                else "\u2013"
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
            "item": b.items_of_order(po),
            "qty": _q(sum((Decimal(line["quantity"]) for line in po["lines"]), Decimal(0))),
            "rate_paise": po["lines"][0]["basic_rate_paise"] if len(po["lines"]) == 1 else None,
            "total_paise": po["total_paise"],
            "delivery_due": po["delivery_due"],
            "status": _words(b.delivery_status(po)),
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
    before = b.ordered_before
    rows = []
    for lid, m in mats.items():
        ordered[lid] += before.get(lid, {"qty": Decimal(0)})["qty"]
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
    for pid in b.projects:
        services = readers.project_services(b.db, b.actor, uuid.UUID(pid))
        for s in sorted(services, key=lambda s: str(s["service_code"])):
            awarded = Decimal(s["awarded"]["net_awarded"])
            approved = Decimal(s["approved_qty"]) if s.get("approved_qty") is not None else None
            rows.append(
                {
                    "project": b.code(pid),
                    "item": s["service_code"],
                    "description": s["title"],
                    "uom": s["unit"],
                    "approved": None if approved is None else _q(approved),
                    "ordered": _q(awarded),
                    "received": None,  # work is certified in running bills, not received
                    "pending": None if approved is None else _q(approved - awarded),
                }
            )
    rows.sort(key=lambda r: str(r["project"]))  # stable: as the items were put on the project
    cols = [
        _col("item", "Item"),
        _col("description", "Description"),
        _col("uom", "UoM"),
        _col("approved", "Approved", "qty"),
        _col("ordered", "Ordered", "qty"),
        _col("received", "Received (live GRN)", "qty"),
        _col("pending", "Pending", "qty"),
        *([_col("project", "Project")] if len(b.projects) > 1 else []),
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
        committed += b.before(pid)
        capex = plan["capex_budget_paise"]
        rows.append(
            {
                "project": p.code,
                "tender_paise": plan["tender_value_paise"],
                "capex_paise": capex,
                "committed_paise": committed,
                "remaining_paise": None if capex is None else capex - committed,
                "utilisation_bp": _tenth(Decimal(committed) * 10000 / capex) if capex else None,
                "services_paise": b.service_committed.get(pid, 0),
            }
        )
    cols = [
        _col("project", "Project"),
        _col("tender_paise", "Tender estimate", "paise"),
        _col("capex_paise", "Approved CAPEX", "paise"),
        _col("committed_paise", "Committed", "paise"),
        _col("remaining_paise", "Remaining", "paise"),
        _col("utilisation_bp", "Utilisation %", "bp"),
        *_services_column(b),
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
                    "item": b.item_of_line(line),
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
        _col("saving_paise", "Saving (₹)", "paise"),
    ]
    return {"columns": cols, "rows": rows}


def _pending_procurement(b: Book) -> dict[str, Any]:
    stages = b.stages
    rows = [
        {
            "requisition": r["number"],
            "item": b.item_of_requisition(r),
            "qty": _q(r["quantity"]),
            "need_by": r["required_by"],
            "priority": _words(r["priority"]),
            "status": _words(stages.get(r["id"], r["status"])),
        }
        for r in b.requisitions
        if stages.get(r["id"]) not in BOUGHT and r["status"] not in ("rejected", "withdrawn")
    ]
    cols = [
        _col("requisition", "Requisition"),
        _col("item", "Item"),
        _col("qty", "Qty", "qty"),
        _col("need_by", "Need by", "date"),
        _col("priority", "Priority"),
        _col("status", "Status"),
    ]
    return {"columns": cols, "rows": rows}


def _vendor_performance(b: Book) -> dict[str, Any]:
    rows = [
        {"vendor": b.vendor(vid), "city": b.vendors[vid].city, **card}
        for vid, card in b.vendor_scores.items()
        if card["orders"] and b.approved(vid)  # prototype: "vendors with order history"
    ]
    # Once there are vendors with a real record, those with a handful of orders are left out.
    rows = [r for r in rows if r["orders"] > ESTABLISHED] or rows
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0), r["vendor"]))
    cols = [
        _col("vendor", "Vendor"),
        _col("city", "City"),
        _col("price_pct", "Price", "pct"),
        _col("delivery_pct", "Delivery", "pct"),
        _col("quality_pct", "Quality", "pct"),
        _col("terms_pct", "Terms", "pct"),
        _col("score", "Overall", "int"),
        _col("on_time_pct", "On-time %", "pct"),
        _col("orders", "Orders", "int"),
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
        if got is not None and got >= ordered:
            continue  # everything arrived; only the order is still open
        rows.append(
            {
                "po": po["number"],
                "vendor": b.vendor(po["vendor_org_id"]),
                "item": b.items_of_order(po),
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
            "status": _words(r["status"]),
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
    b = Book(db, actor, project_id)
    head = {
        "id": key,
        "title": title,
        "description": desc,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "scope": b.code(str(project_id)) if project_id else "all projects",
    }
    if fn is None:
        return {**head, "available": False, "reason": NOT_BUILT[key], "columns": [], "rows": None}
    built = fn(b)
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
    if kind == "pct":
        return f"{Decimal(value).normalize():f}"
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


BOUGHT = ("po_issued", "delivered")
AWAITING_APPROVAL = "awaiting_approval"  # not yet Procurement's, so not in the funnel


def _stages(b: Book) -> dict[str, str]:
    """Where each open requisition is: the same rules as the Dashboard's stage chart."""
    rfq_of: dict[str, dict[str, Any]] = {}
    for rfq in sorted(b.rfqs, key=lambda r: r["created_at"]):
        if rfq["status"] != "cancelled" and rfq["requisition_id"]:
            rfq_of[rfq["requisition_id"]] = rfq
    ids = [uuid.UUID(r["id"]) for r in rfq_of.values()]
    awards = award_statuses(b.db, ids)
    quoted = Counter(str(rfq) for rfq, _ in quoted_vendors(b.db, ids)) if ids else Counter()

    def stage(req: dict[str, Any]) -> str:
        po = b.ordered_requisitions.get(req["id"])
        if po is not None:
            got = b.received_on(po)
            ordered = sum((Decimal(line["quantity"]) for line in po["lines"]), Decimal(0))
            return "delivered" if got is not None and got >= ordered else "po_issued"
        if req["id"] in b.called_off:
            return "po_issued"
        rfq = rfq_of.get(req["id"])
        if rfq is None:
            return "submitted" if req["status"] == "approved" else AWAITING_APPROVAL
        award = awards.get(rfq["id"])
        if award is not None:
            return "po_issued" if award == "approved" else "pending_approval"
        if readers.in_negotiation(b.db, b.actor, rfq["id"]):
            return "negotiation"
        answered = quoted[rfq["id"]]
        asked = len(invited_vendors(b.db, uuid.UUID(rfq["id"])))
        all_in = answered and (answered >= asked or rfq["status"] == "closed")
        return "quotes_received" if all_in else "rfq_issued"

    return {
        r["id"]: stage(r)
        for r in b.requisitions
        if r["status"] not in ("draft", "rejected", "withdrawn")
    }


def _on_time(b: Book) -> Decimal | None:
    """The average on-time record of the active vendor base. Until a vendor has more than
    `ESTABLISHED` orders there is no such base: then every order that counts, as it is."""
    records = [
        Decimal(c["on_time_pct"])
        for c in b.vendor_scores.values()
        if c["orders"] > ESTABLISHED and c["on_time_pct"] is not None
    ]
    if records:
        return sum(records, Decimal(0)) / len(records)
    cards = b.vendor_scores.values()
    counted = sum(c["orders_counted_for_delivery"] for c in cards)
    return Decimal(sum(c["orders_on_time"] for c in cards) * 100) / counted if counted else None


def _by_category(b: Book) -> list[dict[str, Any]]:
    """Orders of this system and what was bought before it, per category, the largest first.
    A project with its own opening figures counts the quantities given with them; another
    counts its imported past purchases."""
    out: dict[str, int] = defaultdict(int)
    for po in b.live_orders:
        for line in po["lines"]:
            out[b.category_of_line(line)] += line["landed_value_paise"]
    opened = {b.code(pid) for pid in b.openings}
    for lid, given in b.ordered_before.items():
        line = (b.materials or {}).get(lid)
        if line is not None and str(line["project_id"]) in b.openings:
            category = b.items.get(str(line["item_id"]), {}).get("category")
            out[str(category or guess_category(line["description"]))] += given["value_paise"]
    for past in all_lines(b.db):
        known = past.project in {p.code for p in b.projects.values()}
        counts = past.project not in opened if known else not b.openings
        if past.source == IMPORTED and counts and b.in_view(past.project):
            out[past.category] += past.amount_paise
    return [
        {"category": k, "value_paise": v}
        for k, v in sorted(out.items(), key=lambda kv: -kv[1])[:TOP_CATEGORIES]
        if v
    ]


def analytics(db: Session, actor: Principal, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    b = book(db, actor, project_id)
    live = sum(po["landed_value_paise"] for po in b.live_orders)
    before = b.before_total
    total = live + before

    savings_by_project: list[dict[str, Any]] = []
    for pid, p in sorted(b.projects.items(), key=lambda kv: kv[1].code):
        found = [
            s
            for s in (b.po_saving(po) for po in b.live_orders if po["project_id"] == pid)
            if s is not None
        ]
        given = b.openings.get(pid)
        savings_by_project.append(
            {
                "project": p.code,
                "live_paise": sum(found) if found else None,
                "legacy_paise": int(given["saving_paise"]) if given else None,
            }
        )
    here = [r["live_paise"] for r in savings_by_project if r["live_paise"] is not None]
    earlier = [r["legacy_paise"] for r in savings_by_project if r["legacy_paise"] is not None]
    saved = sum(here) + sum(earlier) if here or earlier else None

    # VP-1: the vendors' delivery record, and how many approved vendors fall in each band.
    on_time = _on_time(b)
    on_time_note = (
        None
        if on_time is not None
        else NOT_BUILT["receiving"]
        if b.deliveries is None
        else "No order has reached its due date or been fully received yet."
    )
    scored = [
        c["score"]
        for vid, c in b.vendor_scores.items()
        if c["score"] is not None and b.approved(vid)
    ]
    distribution = (
        [
            {"band": label, "vendors": sum(1 for s in scored if score_band(s) == label)}
            for _floor, label in reversed(BANDS)
        ]
        if scored
        else None
    )

    # Requisition -> PO time, for requisitions that have reached a purchase order through an
    # RFQ; a call-off from a bulk order skips the whole chain.
    days = []
    by_id = {r["id"]: r for r in b.requisitions}
    for req_id, po in b.ordered_requisitions.items():
        req = by_id.get(req_id)
        if req is not None and req_id not in b.called_off:
            start = datetime.fromisoformat(req["created_at"])
            days.append((datetime.fromisoformat(po["issued_at"]) - start).total_seconds() / 86400)

    funnel = Counter(b.stages.values())
    return {
        "kpis": {
            "total_procurement_value_paise": total,
            "live_committed_paise": live,
            "imported_committed_paise": before,
            # the orders made here; `savings_total_paise` adds what was saved before them
            "savings_vs_tender_paise": sum(here) if here else None,
            "savings_total_paise": saved,
            "savings_bp_of_value": (
                _round(Decimal(saved) * 10000 / total) if saved is not None and total else None
            ),
            "avg_cycle_days": round(sum(days) / len(days), 1) if days else None,
            "cycle_orders_counted": len(days),
            "cycle_target_days": None,
            "vendor_on_time_pct": (
                None
                if on_time is None
                else str(on_time.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            ),
        },
        "savings_by_project": savings_by_project,
        "funnel": [{"stage": s, "requisitions": funnel[s]} for s in FUNNEL],
        "committed_by_category": _by_category(b),
        "vendor_score_distribution": distribution,
        "not_available": {
            "cycle_target_days": NOT_BUILT["cycle_time_target"],
            **({"vendor_on_time_pct": on_time_note} if on_time_note else {}),
            **(
                {"vendor_score_distribution": NOT_BUILT["vendor_scores"]}
                if distribution is None
                else {}
            ),
            **({} if earlier else {"legacy_savings": NOT_BUILT["legacy_savings"]}),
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


def past_by_category(b: Book) -> list[dict[str, Any]]:
    """Every purchase on record, imported and made here, per category, the largest first."""
    out: dict[str, int] = defaultdict(int)
    for line in every_line(b.db):
        if b.in_view(line.project):
            out[line.category] += line.amount_paise
    top = sorted(out.items(), key=lambda kv: -kv[1])[:TOP_CATEGORIES]
    return [{"category": k, "value_paise": v} for k, v in top]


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
        before = b.ordered_before.get(lid, {"qty": Decimal(0)})["qty"]
        out[key] += Decimal(m["approved_qty"]) - ordered[lid] - before
    return {k: Decimal(_q(v)) for k, v in out.items()}
