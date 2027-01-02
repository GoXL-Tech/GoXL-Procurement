"""The questions the assistant can answer today, and how each is answered.

There is no language model here. No AI provider is approved yet (D24), so every answer is
**read and arranged by rule**, labelled `deterministic`, and says which question it took
itself to be answering. The list follows the suggestions of the reference screen.

Three habits hold throughout:

- a source is read only through `Reads`, which applies the asker's own licence,
  permission and project scope;
- a figure nobody publishes is **named absent**, never shown as a zero or worked out here;
- when part of an answer rests on something this person may not open, the answer says so.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.modules.procurement_assistant.sources import Reads

MAX_ROWS = 50
# One comparative statement is read per RFQ, so a very long list is cut and says so.
MAX_COMPARED = 100

OPEN_REQUISITIONS = ("pending_approval", "clarification", "approved")
CLOSED_SOURCE = "This part of the answer is not open to you, so it was left out."


@dataclass(frozen=True)
class Ask:
    reads: Reads
    text: str
    # None: every project the person may see. The sources apply that limit themselves.
    projects: frozenset[str] | None
    today: dt.date

    def covers(self, project_id: Any) -> bool:
        return self.projects is None or str(project_id) in self.projects

    def rows(self, name: str) -> list[dict[str, Any]] | None:
        """A listing source, narrowed to the projects asked about."""
        found = self.reads.get(name)
        if found is None:
            return None
        return [r for r in found if self.covers(r["project_id"])]


@dataclass
class Answer:
    summary: str
    columns: list[tuple[str, str, str]] = field(default_factory=list)  # key, label, type
    rows: list[dict[str, Any]] = field(default_factory=list)
    figures: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    not_available: list[dict[str, str]] = field(default_factory=list)

    def without(self, source: str) -> None:
        self.not_available.append({"id": source, "reason": CLOSED_SOURCE})


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    needs: tuple[str, ...]  # every one must be open, or the question is not offered
    pattern: re.Pattern[str]
    answer: Callable[[Ask], Answer]


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


# -- what is still to be bought ---------------------------------------------------------------


def _unordered(ask: Ask, out: Answer) -> list[dict[str, Any]]:
    """Requisitions with no purchase order yet, each with the stage it has reached."""
    requisitions = ask.rows("requisitions") or []
    rfqs = ask.rows("rfqs")
    orders = ask.rows("orders")
    if rfqs is None:
        out.without("rfqs")
    if orders is None:
        out.without("orders")

    # Newest first, so the first live RFQ met for a requisition is the current one.
    rfq_of: dict[str, dict[str, Any]] = {}
    requisition_of: dict[str, str] = {}
    for rfq in rfqs or []:
        if rfq["requisition_id"] is None:
            continue  # a bulk RFQ buys for no single requisition
        requisition_of[rfq["id"]] = rfq["requisition_id"]
        if rfq["status"] != "cancelled":
            rfq_of.setdefault(rfq["requisition_id"], rfq)
    ordered = {
        requisition_of.get(o["rfq_id"])
        for o in orders or []
        if o["rfq_id"] and o["status"] != "cancelled"
    }
    rows = []
    for r in requisitions:
        if r["status"] not in OPEN_REQUISITIONS or r["id"] in ordered:
            continue
        rfq_row = rfq_of.get(r["id"])
        rows.append(
            {
                "requisition": r["number"],
                "project_id": r["project_id"],
                "description": r["description"],
                "quantity": r["quantity"],
                "uom": r["uom"],
                "required_by": r["required_by"],
                "priority": r["priority"],
                "estimated_value_paise": r["estimated_value_paise"],
                "requisition_status": r["status"],
                "rfq": rfq_row["number"] if rfq_row else None,
                "rfq_status": rfq_row["status"] if rfq_row else None,
            }
        )
    out.notes.append(
        "'Not ordered' means no purchase order you may see. An order on a project you"
        " cannot open would not show here."
    )
    return rows


_REQUISITION_COLUMNS = [
    ("requisition", "Requisition", "text"),
    ("project", "Project", "text"),
    ("description", "Material or service", "text"),
    ("quantity", "Quantity", "quantity"),
    ("uom", "Unit", "text"),
    ("required_by", "Required by", "date"),
    ("priority", "Priority", "text"),
    ("estimated_value_paise", "Estimated value", "paise"),
    ("requisition_status", "Requisition status", "text"),
    ("rfq", "RFQ", "text"),
    ("rfq_status", "RFQ status", "text"),
]


def pending_procurement(ask: Ask) -> Answer:
    out = Answer("", columns=list(_REQUISITION_COLUMNS))
    out.rows = sorted(_unordered(ask, out), key=lambda r: r["required_by"])
    valued = [r["estimated_value_paise"] for r in out.rows]
    unvalued = sum(1 for v in valued if v is None)
    out.figures = {
        "requisitions": len(out.rows),
        "estimated_value_paise": sum(v for v in valued if v is not None),
        "without_an_estimate": unvalued,
    }
    if unvalued:
        out.notes.append(
            f"{_count(unvalued, 'requisition')} without an estimate, so the total value"
            " leaves them out."
        )
    out.summary = f"{_count(len(out.rows), 'requisition')} raised and not ordered yet."
    return out


def urgent(ask: Ask) -> Answer:
    out = Answer("", columns=list(_REQUISITION_COLUMNS))
    today = ask.today.isoformat()
    out.rows = sorted(
        (
            r
            for r in _unordered(ask, out)
            if r["priority"] in ("critical", "urgent") or r["required_by"] < today
        ),
        key=lambda r: (r["required_by"], r["priority"]),
    )
    late = sum(1 for r in out.rows if r["required_by"] < today)
    out.figures = {"requisitions": len(out.rows), "past_required_date": late}
    out.notes.append(
        "Urgent means marked critical or urgent by the person who raised it, or already"
        " past its required date. No rule says how many days ahead counts as urgent."
    )
    out.summary = (
        f"{_count(len(out.rows), 'requisition')} marked critical or urgent, or past the"
        f" required date, and not ordered yet; {late} already past it."
    )
    return out


# -- quotations -------------------------------------------------------------------------------


def _undecided(ask: Ask, out: Answer) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """The comparative statement of every RFQ that has quotes and no approved award."""
    live = [r for r in ask.rows("rfqs") or [] if r["status"] in ("open", "closed")]
    if len(live) > MAX_COMPARED:
        out.notes.append(
            f"Only the newest {MAX_COMPARED} of {len(live)} RFQs were compared."
            " Ask about one project to see the rest."
        )
    found, unread = [], 0
    for rfq in live[:MAX_COMPARED]:
        statement = ask.reads.get("comparison", uuid.UUID(rfq["id"]))
        if statement is None:
            unread += 1
            continue
        award = statement["award"]
        if statement["counts"]["quotes"] and not (award and award["status"] == "approved"):
            found.append((rfq, statement))
    if unread:
        out.notes.append(f"{_count(unread, 'RFQ')} could not be opened by you and left out.")
    return found


def _vendor_names(ask: Ask, out: Answer, rows: list[dict[str, Any]]) -> None:
    """Put a name to each vendor id, where this person may open the vendor list."""
    if not rows:
        return
    names = ask.reads.get("vendor_names")
    if names is None:
        out.without("vendor_names")
    for r in rows:
        r["vendor"] = (names or {}).get(str(r["vendor_org_id"]))


def over_capex(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("rfq", "RFQ", "text"),
            ("project", "Project", "text"),
            ("description", "Material or service", "text"),
            ("vendor", "Vendor", "text"),
            ("rank", "Rank", "integer"),
            ("landed_rate_paise", "Landed rate", "paise"),
            ("capex_rate_paise", "CAPEX rate", "paise"),
            ("over_by_paise", "Over by, per unit", "paise"),
        ],
    )
    unrated = 0
    for rfq, statement in _undecided(ask, out):
        capex = statement["references"]["capex_rate_paise"]
        if capex is None:
            unrated += 1
            continue
        for q in statement["quotes"]:
            if q["status"] == "submitted" and "capex" in q["above_reference"]:
                out.rows.append(
                    {
                        "rfq": rfq["number"],
                        "project_id": rfq["project_id"],
                        "description": rfq["description"],
                        "vendor_org_id": str(q["vendor_org_id"]),
                        "rank": q["rank"],
                        "landed_rate_paise": int(q["landed_rate_paise"]),
                        "capex_rate_paise": capex,
                        "over_by_paise": int(q["landed_rate_paise"]) - capex,
                    }
                )
    out.rows.sort(key=lambda r: -r["over_by_paise"])
    _vendor_names(ask, out, out.rows)
    rfqs = len({r["rfq"] for r in out.rows})
    out.figures = {"quotations": len(out.rows), "rfqs": rfqs, "rfqs_without_capex_rate": unrated}
    if unrated:
        out.notes.append(
            f"{_count(unrated, 'RFQ')} with quotations and no CAPEX rate to compare them"
            " with. That is not the same as being within budget."
        )
    out.summary = (
        f"{_count(len(out.rows), 'quotation')} above the approved CAPEX rate, on"
        f" {_count(rfqs, 'RFQ')} not awarded yet."
    )
    return out


def lowest_landed(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("rfq", "RFQ", "text"),
            ("project", "Project", "text"),
            ("description", "Material or service", "text"),
            ("vendor", "Lowest vendor (L1)", "text"),
            ("landed_rate_paise", "Landed rate", "paise"),
            ("quotes", "Quotations", "integer"),
            ("minimum_quotations", "Quotations needed", "integer"),
            ("expired", "Offer expired", "boolean"),
        ],
    )
    for rfq, statement in _undecided(ask, out):
        for q in statement["quotes"]:
            if q["rank"] == 1:
                out.rows.append(
                    {
                        "rfq": rfq["number"],
                        "project_id": rfq["project_id"],
                        "description": rfq["description"],
                        "vendor_org_id": str(q["vendor_org_id"]),
                        "landed_rate_paise": int(q["landed_rate_paise"]),
                        "quotes": statement["counts"]["quotes"],
                        "minimum_quotations": statement["minimum_quotations"],
                        "expired": q["expired"],
                    }
                )
    _vendor_names(ask, out, out.rows)
    rfqs = len({r["rfq"] for r in out.rows})
    out.figures = {"rfqs": rfqs}
    out.notes.append(
        "Landed rate is basic plus freight plus other charges, before GST. The lowest rate"
        " is not a recommendation: the award is a person's decision."
    )
    out.summary = f"The lowest landed rate on {_count(rfqs, 'RFQ')} not awarded yet."
    return out


def no_quotations(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("rfq", "RFQ", "text"),
            ("project", "Project", "text"),
            ("description", "Material or service", "text"),
            ("quotation_deadline", "Quotation deadline", "date"),
            ("invited", "Vendors invited", "integer"),
            ("quoted", "Vendors quoted", "integer"),
        ],
    )
    live = [r for r in ask.rows("rfqs") or [] if r["status"] == "open"]
    counts = ask.reads.get("quote_counts", [uuid.UUID(r["id"]) for r in live]) or {}
    for rfq in live:
        invited = len(ask.reads.get("rfq_vendors", uuid.UUID(rfq["id"])) or [])
        quoted = int(counts.get(rfq["id"], 0))
        if quoted < invited:
            out.rows.append(
                {
                    "rfq": rfq["number"],
                    "project_id": rfq["project_id"],
                    "description": rfq["description"],
                    "quotation_deadline": rfq["quotation_deadline"],
                    "invited": invited,
                    "quoted": quoted,
                }
            )
    out.rows.sort(key=lambda r: (r["quoted"], r["quotation_deadline"] or "9999"))
    none = sum(1 for r in out.rows if r["quoted"] == 0)
    out.figures = {"rfqs": len(out.rows), "with_no_quotation": none}
    out.summary = (
        f"{_count(len(out.rows), 'open RFQ')} still waiting for a quotation from at least"
        f" one vendor; {none} with none at all."
    )
    return out


# -- orders -----------------------------------------------------------------------------------


def _order_row(o: dict[str, Any]) -> dict[str, Any]:
    return {
        "order": o["number"],
        "project_id": o["project_id"],
        "vendor_org_id": o["vendor_org_id"],
        "issued_on": o["issued_at"][:10],
        "delivery_due": o["delivery_due"],
        "total_paise": o["total_paise"],
    }


_ORDER_COLUMNS = [
    ("order", "Purchase order", "text"),
    ("project", "Project", "text"),
    ("vendor", "Vendor", "text"),
    ("issued_on", "Issued on", "date"),
    ("delivery_due", "Delivery due", "date"),
]


def late_deliveries(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            *_ORDER_COLUMNS,
            ("days_late", "Days late", "integer"),
            ("dispatched_on", "Dispatched on", "date"),
            ("total_paise", "Order value with GST", "paise"),
        ],
    )
    for o in ask.rows("orders") or []:
        if o["overdue"]:
            due = dt.date.fromisoformat(o["delivery_due"])
            out.rows.append(
                {
                    **_order_row(o),
                    "days_late": (ask.today - due).days,
                    "dispatched_on": o["dispatched_on"],
                }
            )
    out.rows.sort(key=lambda r: -r["days_late"])
    _vendor_names(ask, out, out.rows)
    vendors = len({r["vendor_org_id"] for r in out.rows})
    out.figures = {"orders": len(out.rows), "vendors": vendors}
    out.notes.append(
        "Late means the order is still open past its delivery date. Part of it may already"
        " have been received."
    )
    out.summary = (
        f"{_count(len(out.rows), 'open purchase order')} past the delivery date, from"
        f" {_count(vendors, 'vendor')}."
    )
    return out


def unacknowledged(ask: Ask) -> Answer:
    out = Answer("", columns=[*_ORDER_COLUMNS, ("total_paise", "Order value with GST", "paise")])
    out.rows = sorted(
        (_order_row(o) for o in ask.rows("orders") or [] if o["status"] == "issued"),
        key=lambda r: r["issued_on"],
    )
    _vendor_names(ask, out, out.rows)
    value = sum(r["total_paise"] for r in out.rows)
    out.figures = {"orders": len(out.rows), "value_paise": value}
    out.summary = f"{_count(len(out.rows), 'purchase order')} not acknowledged by the vendor yet."
    return out


def committed(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("project", "Project", "text"),
            ("orders", "Orders", "integer"),
            ("committed_paise", "Committed", "paise"),
        ],
    )
    found = ask.reads.get("committed") or {"projects": []}
    out.rows = sorted(
        (dict(r) for r in found["projects"] if ask.covers(r["project_id"])),
        key=lambda r: -r["committed_paise"],
    )
    out.figures = {
        "orders": sum(r["orders"] for r in out.rows),
        "committed_paise": sum(r["committed_paise"] for r in out.rows),
    }
    out.notes.append(
        "Committed is the value of purchase orders and service orders placed, with GST."
        " It is not money spent."
    )
    out.summary = (
        f"{_count(out.figures['orders'], 'order')} placed on {_count(len(out.rows), 'project')}."
    )
    return out


def bulk_orders(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("bulk_order_number", "Bulk order", "text"),
            ("item", "Material", "text"),
            ("vendor", "Vendor", "text"),
            ("project", "Project", "text"),
            ("site", "Site", "text"),
            ("allocated", "Allocated", "quantity"),
            ("called_off", "Called off", "quantity"),
            ("balance", "Balance", "quantity"),
            ("status", "Status", "text"),
        ],
    )
    for r in ask.reads.get("bulk_orders") or []:
        # A bulk order's unassigned pool belongs to no project, so it is left out when one
        # is asked about.
        if r["status"] == "active" and ask.covers(r["project_id"]):
            out.rows.append({key: r.get(key) for key, _, _ in out.columns if key != "project"})
            out.rows[-1]["project_id"] = r["project_id"]
    orders = len({r["bulk_order_number"] for r in out.rows})
    out.figures = {"bulk_orders": orders}
    out.summary = f"{_count(orders, 'active bulk order')} and what each site has called off."
    return out


# -- money, approvals and the market ----------------------------------------------------------


def savings(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("project", "Project", "text"),
            ("tender_value_paise", "Tender value", "paise"),
            ("capex_budget_paise", "CAPEX budget", "paise"),
            ("planned_saving_paise", "Planned saving", "paise"),
            ("achieved_saving_paise", "Saving achieved so far", "paise"),
        ],
    )
    achieved = ask.reads.get("savings_achieved")
    if achieved is None:
        out.without("savings_achieved")
    for p in ask.rows("capex_plans") or []:
        out.rows.append(
            {
                "project_id": p["project_id"],
                "tender_value_paise": p["tender_value_paise"],
                "capex_budget_paise": p["capex_budget_paise"],
                "planned_saving_paise": p["planned_saving_paise"],
                "achieved_saving_paise": (achieved or {}).get(str(p["project_id"])),
            }
        )
    known = [r["achieved_saving_paise"] for r in out.rows if r["achieved_saving_paise"] is not None]
    out.figures = {
        "planned_saving_paise": sum(r["planned_saving_paise"] or 0 for r in out.rows),
        # Unknown is not zero.
        "achieved_saving_paise": sum(known) if known else None,
    }
    out.notes.append(
        "Achieved is the tender value less the landed value of the orders placed so far. An"
        " order whose material has no tender rate is left out."
    )
    out.summary = f"The saving planned on {_count(len(out.rows), 'project')}, and" + (
        f" what orders have achieved so far on {len(known)} of them."
        if known
        else " no achieved saving that can be shown yet."
    )
    return out


def approvals(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("kind", "Approval", "text"),
            ("open", "Open", "integer"),
            ("open_value_paise", "Value", "paise"),
        ],
    )
    found = ask.reads.get("approvals") or {}
    out.rows = [{"kind": k, **v} for k, v in sorted((found.get("by_ladder") or {}).items())]
    keys = ("open", "open_value_paise", "on_hold", "waiting_for_me", "waiting_for_me_value_paise")
    out.figures = {k: found.get(k, 0) for k in keys}
    if ask.projects is not None:
        out.notes.append("Approvals are not split by project, so these cover every project.")
    if found.get("scope") == "mine":
        out.notes.append("These are the approvals you raised, acted on, or can act on.")
    out.summary = (
        f"{_count(out.figures['open'], 'approval')} open;"
        f" {out.figures['waiting_for_me']} waiting for you."
    )
    return out


# Words that name no material on their own.
_COMMON = {"and", "the", "for", "other", "metal", "materials", "structures"}
_SAME = {"rebar": "tmt", "rebars": "tmt", "diesel": "hsd", "aluminum": "aluminium"}


def _named(ask: Ask, found: list[dict[str, Any]], *keys: str) -> list[dict[str, Any]]:
    """The rows whose own words the question uses; none when it names nothing known."""
    asked = {_SAME.get(w, w) for w in re.findall(r"[a-z]+", ask.text.lower())} - _COMMON
    return [
        r
        for r in found
        if asked & (set(re.findall(r"[a-z]+", " ".join(str(r[k]) for k in keys).lower())) - _COMMON)
    ]


def market_rates(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("name", "Material", "text"),
            ("group", "Group", "text"),
            ("month", "Month", "date"),
            ("value", "Index", "number"),
            ("provisional", "Provisional", "boolean"),
            ("change_month_pct", "Change on the month", "percent"),
            ("change_12_months_pct", "Change over 12 months", "percent"),
        ],
    )
    found = ask.reads.get("market_rates") or {"materials": []}
    cards = found["materials"]
    named = _named(ask, cards, "name", "group")
    for c in named or cards:
        row = {key: c[key] for key, _, _ in out.columns}
        row["month"] = c["month"].isoformat()
        out.rows.append(row)
    out.figures = {"materials": len(out.rows)}
    out.notes.append("These are official price indices, not a rate per unit in rupees.")
    if not cards:
        out.summary = "No official index has been loaded yet."
    elif named:
        out.summary = f"The latest official index of {_count(len(named), 'material')}."
    else:
        out.summary = (
            "No followed material was named, so this is the latest official index of all"
            f" {len(cards)}."
        )
    return out


# -- bills, invoices and tax ------------------------------------------------------------------


def _cols(row: dict[str, Any], out: Answer) -> dict[str, Any]:
    """The columns shown, taken from the owning module's own row."""
    return {key: row.get(key) for key, _, _ in out.columns if key != "project"}


def _company_wide(ask: Ask, out: Answer, what: str) -> None:
    if ask.projects is not None:
        out.notes.append(f"{what} are not split by project, so these cover every project.")


def bills(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("ref", "Bill", "text"),
            ("vendor_name", "Vendor", "text"),
            ("project", "Project", "text"),
            ("description", "For", "text"),
            ("amount_paise", "Amount", "paise"),
            ("due_date", "Due", "date"),
            ("days_overdue", "Days overdue", "integer"),
            ("status", "Status", "text"),
        ],
    )
    for b in ask.rows("bills") or []:
        out.rows.append(
            {**_cols(b, out), "project_id": b["project_id"], "days_overdue": b["days_overdue"]}
        )
    late = [r for r in out.rows if r["days_overdue"] > 0]
    out.figures = {
        "bills": len(out.rows),
        "unpaid_paise": sum(r["amount_paise"] for r in out.rows),
        "overdue_bills": len(late),
        "overdue_paise": sum(r["amount_paise"] for r in late),
    }
    if ask.projects is None:
        out.notes.append("Bills are kept for the whole company, as on the Bills screen.")
    else:
        out.notes.append("A bill recorded without a project is left out.")
    out.notes.append("Days overdue below zero are the days left.")
    out.summary = f"{_count(len(out.rows), 'unpaid bill')}, {len(late)} of them overdue."
    return out


def invoices(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("invoice_no", "Invoice", "text"),
            ("po_number", "Purchase order", "text"),
            ("vendor_name", "Vendor", "text"),
            ("project", "Project", "text"),
            ("total_paise", "Total with GST", "paise"),
            ("status", "Status", "text"),
            ("problems", "What does not match", "text"),
            ("due_date", "Due", "date"),
        ],
    )
    for i in ask.rows("invoices") or []:
        if i["status"] in ("submitted", "mismatch", "verified", "approved"):
            out.rows.append(
                {
                    **_cols(i, out),
                    "project_id": i["project_id"],
                    "problems": "; ".join(map(str, i["match_issues"] or [])) or None,
                }
            )
    out.rows.sort(key=lambda r: (r["status"] != "mismatch", r["due_date"]))
    failed = sum(1 for r in out.rows if r["status"] == "mismatch")
    out.figures = {
        "invoices": len(out.rows),
        "failed_match": failed,
        "value_paise": sum(r["total_paise"] for r in out.rows),
    }
    out.summary = (
        f"{_count(len(out.rows), 'invoice')} waiting for a step; {failed} failed the three-way"
        " match."
    )
    return out


def actual_spend(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("project", "Project", "text"),
            ("invoices", "Invoices accepted", "integer"),
            ("invoiced_paise", "Invoiced with GST", "paise"),
            ("paid_paise", "Paid", "paise"),
        ],
    )
    by_project: dict[str, dict[str, Any]] = {}
    for i in ask.rows("invoices") or []:
        if i["status"] not in ("verified", "approved", "paid"):
            continue
        row = by_project.setdefault(
            i["project_id"],
            {"project_id": i["project_id"], "invoices": 0, "invoiced_paise": 0, "paid_paise": 0},
        )
        row["invoices"] += 1
        row["invoiced_paise"] += i["total_paise"]
        row["paid_paise"] += i["total_paise"] if i["status"] == "paid" else 0
    out.rows = sorted(by_project.values(), key=lambda r: -r["invoiced_paise"])
    out.figures = {
        key: sum(r[key] for r in out.rows) for key in ("invoices", "invoiced_paise", "paid_paise")
    }
    out.notes.append(
        "Counted from purchase invoices that passed verification. Service order bills and"
        " bills entered by hand are not in it."
    )
    out.summary = (
        f"{_count(out.figures['invoices'], 'purchase invoice')} accepted on"
        f" {_count(len(out.rows), 'project')}."
    )
    return out


def gst(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("vendor_name", "Vendor", "text"),
            ("vendor_gstin", "GSTIN", "text"),
            ("gstin_status", "GSTIN status", "text"),
            ("invoices", "Invoices", "integer"),
            ("itc_at_risk_paise", "Credit at risk", "paise"),
            ("proofs_to_verify", "Proofs to verify", "integer"),
        ],
    )
    found = ask.reads.get("gst_vendors") or []
    out.rows = [_cols(v, out) for v in found if v["itc_at_risk_paise"] or v["proofs_to_verify"]]
    out.figures = {
        "vendors": len(out.rows),
        "itc_at_risk_paise": sum(r["itc_at_risk_paise"] for r in out.rows),
    }
    _company_wide(ask, out, "GST figures")
    out.notes.append(
        "At risk means the invoice's tax is not confirmed in the GSTR-2B you uploaded, or no"
        " GSTR-2B has been checked for it yet."
    )
    out.summary = f"GST credit is at risk or waiting on {_count(len(out.rows), 'vendor')}."
    return out


# -- goods and work ---------------------------------------------------------------------------


def stock(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("item_code", "Item", "text"),
            ("description", "Material", "text"),
            ("store_name", "Store", "text"),
            ("project", "Project", "text"),
            ("qty", "In stock", "quantity"),
            ("uom", "Unit", "text"),
            ("min_qty", "Minimum", "quantity"),
            ("status", "Status", "text"),
            ("value_paise", "Value", "paise"),
        ],
    )
    held = ask.rows("stock") or []
    named = _named(ask, held, "description")
    order = {"out_of_stock": 0, "low": 1, "ok": 2, "excess": 3}
    for s in sorted(named or held, key=lambda s: (order.get(s["status"], 9), s["item_code"])):
        out.rows.append({**_cols(s, out), "project_id": s["project_id"]})
    short = sum(1 for r in out.rows if r["status"] in ("out_of_stock", "low"))
    out.figures = {
        "stock_lines": len(out.rows),
        "low_or_finished": short,
        "value_paise": sum(r["value_paise"] for r in out.rows),
    }
    out.notes.append("Only the stores you may see. Low means under the minimum set for the item.")
    out.summary = f"{_count(len(out.rows), 'stock line')}, {short} low or finished."
    return out


def expected(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("po_number", "Purchase order", "text"),
            ("vendor_name", "Vendor", "text"),
            ("project", "Project", "text"),
            ("description", "Material", "text"),
            ("ordered", "Ordered", "quantity"),
            ("received", "Received", "quantity"),
            ("pending", "Still to come", "quantity"),
            ("uom", "Unit", "text"),
            ("delivery_due", "Delivery due", "date"),
            ("overdue", "Past due", "boolean"),
        ],
    )
    for d in ask.rows("deliveries") or []:
        out.rows.append({**_cols(d, out), "project_id": d["project_id"]})
    late = sum(1 for r in out.rows if r["overdue"])
    out.figures = {"deliveries": len(out.rows), "past_due": late}
    out.summary = (
        f"{_count(len(out.rows), 'delivery', 'deliveries')} still to come, {late} past due."
    )
    return out


def service_orders(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("order_no", "Service order", "text"),
            ("title", "Work", "text"),
            ("vendor", "Contractor", "text"),
            ("project", "Project", "text"),
            ("status", "Status", "text"),
            ("value_paise", "Order value", "paise"),
            ("billed_paise", "Billed", "paise"),
        ],
    )
    for o in ask.rows("service_orders") or []:
        if o["status"] not in ("draft", "rejected", "cancelled"):
            out.rows.append(
                {
                    **_cols(o, out),
                    "project_id": o["project_id"],
                    "vendor_org_id": str(o["vendor_org_id"]),
                }
            )
    _vendor_names(ask, out, out.rows)
    out.figures = {
        "service_orders": len(out.rows),
        "value_paise": sum(r["value_paise"] for r in out.rows),
        "billed_paise": sum(r["billed_paise"] for r in out.rows),
    }
    if ask.projects is None:
        out.notes.append("Every service order of the company, as on its own screen.")
    out.summary = f"{_count(len(out.rows), 'service order')} and what has been billed on each."
    return out


def negotiations(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("rfq_number", "RFQ", "text"),
            ("description", "Material or service", "text"),
            ("status", "Status", "text"),
            ("vendors", "Vendors shortlisted", "integer"),
            ("rounds", "Rounds", "integer"),
            ("round_open", "Round open now", "boolean"),
        ],
    )
    found = ask.reads.get("negotiations") or {"counts": {}, "negotiations": []}
    out.rows = [
        _cols(n, out) for n in found["negotiations"] if n["status"] in ("shortlist_pending", "open")
    ]
    out.figures = {
        "going_on": len(out.rows),
        "finalised": found["counts"].get("finalised", 0),
        "negotiated_saving_paise": found["counts"].get("negotiated_saving_paise", 0),
    }
    _company_wide(ask, out, "Negotiations")
    out.summary = (
        f"{_count(len(out.rows), 'negotiation')} going on; {out.figures['finalised']} finalised."
    )
    return out


# -- planning and looking back ----------------------------------------------------------------


def to_procure(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("item_code", "Item", "text"),
            ("description", "Material", "text"),
            ("project", "Project", "text"),
            ("quantity", "Quantity", "quantity"),
            ("uom", "Unit", "text"),
            ("needed_on_site", "Needed on site", "date"),
            ("release_rfq_by", "Send the RFQ by", "date"),
            ("status", "Status", "text"),
            ("delay_days", "Days it will be late", "integer"),
        ],
    )
    for i in ask.rows("plan") or []:
        if i["status"] in ("overdue", "due_soon"):
            out.rows.append({**_cols(i, out), "project_id": i["project_id"]})
    out.rows.sort(key=lambda r: r["release_rfq_by"])
    late = sum(1 for r in out.rows if r["status"] == "overdue")
    out.figures = {"materials": len(out.rows), "overdue": late}
    out.summary = (
        f"{_count(len(out.rows), 'planned material')} due to be procured, {late} already past"
        " the date to send the RFQ."
    )
    return out


def forecast(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("category", "Category", "text"),
            ("uom", "Unit", "text"),
            ("last12_qty", "Last 12 months", "quantity"),
            ("forecast_qty", "Next 12 months", "quantity"),
            ("forecast_amount_paise", "Forecast value", "paise"),
            ("vs_last12_pct", "Change in value", "percent"),
        ],
    )
    found = ask.reads.get("forecast") or {"by_category": [], "kpis": {}}
    out.rows = [_cols(c, out) for c in found["by_category"]]
    out.figures = {
        "forecast_12_months_paise": found["kpis"].get("forecast_12m_paise", 0),
        "last_12_months_paise": found["kpis"].get("last_12m_paise", 0),
    }
    _company_wide(ask, out, "Forecasts")
    out.notes.append(
        "Worked out by season and trend from the last 24 complete months, so this month's orders"
        " are not in it yet. It is an estimate, not a budget."
    )
    out.summary = (
        f"The next 12 months for {_count(len(out.rows), 'category', 'categories')}."
        if out.rows
        else "There are no past purchases to forecast from yet."
    )
    return out


def vendor_performance(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("vendor", "Vendor", "text"),
            ("score", "Score", "integer"),
            ("orders", "Purchase orders", "integer"),
            ("price_pct", "Price", "percent"),
            ("on_time_pct", "On time", "percent"),
            ("quality_pct", "Quality", "percent"),
            ("terms_pct", "Terms", "percent"),
        ],
    )
    found = ask.reads.get("vendor_scores") or {"rows": []}
    out.rows = [_cols(v, out) for v in found["rows"] or []]
    for key, reason in (found.get("not_shown") or {}).items():
        out.not_available.append({"id": key, "reason": reason})
    out.figures = {"vendors": len(out.rows)}
    _company_wide(ask, out, "Vendor scores")
    out.notes.append("Best score first. A vendor with no order yet has no score.")
    out.summary = f"The score of {_count(len(out.rows), 'vendor')} you have ordered from."
    return out


# -- what was bought before, assets, codes and each project ------------------------------------

_QUARTER = re.compile(r"\bq([1-4])\b|\b(first|second|third|fourth) quarter\b", re.IGNORECASE)
_NTH = {"first": 1, "second": 2, "third": 3, "fourth": 4}


def _period(ask: Ask) -> tuple[dt.date | None, dt.date | None, str]:
    """The dates a question names: a year, last year, this year, a quarter, last quarter.
    Calendar years and quarters, as on the Past Data screen."""
    words, today = ask.text.lower(), ask.today
    year = None
    named = re.search(r"\b(19|20)\d\d\b", words)
    if named:
        year = int(named.group())
    elif re.search(r"\b(last|previous) year\b", words):
        year = today.year - 1
    elif "this year" in words:
        year = today.year
    asked = _QUARTER.search(words)
    quarter = (int(asked.group(1)) if asked.group(1) else _NTH[asked.group(2)]) if asked else None
    if re.search(r"\b(last|previous) quarter\b", words):
        before = today.replace(month=3 * ((today.month - 1) // 3) + 1, day=1) - dt.timedelta(days=1)
        year, quarter = before.year, (before.month - 1) // 3 + 1
    if quarter:
        year = year or today.year
        first = dt.date(year, 3 * quarter - 2, 1)
        after = dt.date(year + quarter // 4, 3 * quarter % 12 + 1, 1)
        return first, after - dt.timedelta(days=1), f"in quarter {quarter} of {year}"
    if year:
        return dt.date(year, 1, 1), dt.date(year, 12, 31), f"in {year}"
    return None, None, "in all the years on record"


def past_purchases(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("category", "Category", "text"),
            ("vendor", "Largest vendor", "text"),
            ("purchases", "Purchases", "integer"),
            ("amount_paise", "Amount", "paise"),
        ],
    )
    first, last, when = _period(ask)
    found = ask.reads.get("purchases") or []
    if ask.projects is not None:
        names = {p["code"] for p in ask.reads.get("projects") or [] if str(p["id"]) in ask.projects}
        found = [r for r in found if r["project"] in names]
    # Every vendor known, so that one with nothing in the period answers "0", not for all.
    known = {r["vendor"] for r in found if r["vendor"]}
    known |= set((ask.reads.get("vendor_names") or {}).values())
    vendors = _vendors_named(ask, known)
    found = [r for r in found if first is None or (last and first <= r["date"] <= last)]
    if vendors:
        found = [r for r in found if r["vendor"] in vendors]
        when += f" from {', '.join(sorted(vendors))}"
    elif re.search(r"\bfrom\b(?! which)", ask.text.lower()):
        out.notes.append("No vendor in the question was recognised, so this covers them all.")
    groups: dict[str, dict[str, Any]] = {}
    for r in found:
        g = groups.setdefault(r["category"], {"purchases": 0, "amount_paise": 0, "by": {}})
        g["purchases"] += 1
        g["amount_paise"] += r["amount_paise"]
        who = r["vendor"] or "Not recorded"
        g["by"][who] = g["by"].get(who, 0) + r["amount_paise"]
    for category, g in groups.items():
        by = g.pop("by")
        out.rows.append({"category": category, "vendor": max(by, key=lambda v: by[v]), **g})
    out.rows.sort(key=lambda r: -r["amount_paise"])
    total = sum(r["amount_paise"] for r in out.rows)
    out.figures = {"purchases": len(found), "amount_paise": total}
    out.notes.append("The purchases you imported and the orders placed here, by calendar year.")
    out.summary = f"{_count(len(found), 'purchase')} {when}."
    return out


def _vendors_named(ask: Ask, names: set[str]) -> set[str]:
    """Vendors the question names by the first word of their name, or the whole of it."""
    words = set(re.findall(r"[a-z0-9]+", ask.text.lower()))
    firsts = {n: re.findall(r"[a-z0-9]+", n.lower()) for n in names}
    return {n for n, w in firsts.items() if w and len(w[0]) > 2 and w[0] in words - _COMMON}


def assets(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("asset_no", "Asset", "text"),
            ("description", "What it is", "text"),
            ("project", "Project", "text"),
            ("status", "Status", "text"),
            ("cost_paise", "Cost", "paise"),
            ("this_fy_paise", "Depreciation this year", "paise"),
            ("book_value_paise", "Worth now", "paise"),
        ],
    )
    for a in ask.rows("assets") or []:
        if a["status"] != "disposed":
            out.rows.append({**_cols(a, out), "project_id": a["project_id"]})
    out.rows.sort(key=lambda r: -(r["book_value_paise"] or 0))
    out.figures = {
        "assets": len(out.rows),
        "cost_paise": sum(r["cost_paise"] or 0 for r in out.rows),
        "depreciation_this_year_paise": sum(r["this_fy_paise"] or 0 for r in out.rows),
        "book_value_paise": sum(r["book_value_paise"] or 0 for r in out.rows),
    }
    out.notes.append("Assets that were sold or scrapped are left out.")
    out.summary = f"{_count(len(out.rows), 'asset')} in use, idle or under repair."
    return out


def due_this_week(ask: Ask) -> Answer:
    """Unpaid bills falling due in the next seven days, and deliveries expected by then."""
    out = bills(ask)
    out.rows = [r for r in out.rows if -7 <= r["days_overdue"] <= 0]
    out.rows.sort(key=lambda r: -r["days_overdue"])
    out.figures = {
        "bills": len(out.rows),
        "amount_paise": sum(r["amount_paise"] for r in out.rows),
    }
    if ask.reads.open("orders"):
        last = (ask.today + dt.timedelta(days=7)).isoformat()
        coming = [
            o
            for o in ask.rows("orders") or []
            if o["status"] in ("issued", "acknowledged")
            and ask.today.isoformat() <= str(o["delivery_due"] or "")[:10] <= last
        ]
        out.figures["orders_to_arrive"] = len(coming)
    out.notes.append("Bills already past their date are in the answer about overdue bills.")
    out.summary = f"{_count(len(out.rows), 'bill')} to pay in the next seven days."
    return out


def hsn_codes(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("code", "HSN / SAC", "text"),
            ("invoices", "Invoices", "integer"),
            ("taxable_paise", "Value", "paise"),
            ("tax_paise", "Tax", "paise"),
            ("itc_eligible_paise", "Credit safe", "paise"),
        ],
    )
    found = ask.reads.get("hsn_codes") or []
    named = {w for w in re.findall(r"\b\d{4,8}\b", ask.text)}
    chosen = [r for r in found if r["code"] in named] if named else found
    out.rows = [_cols(r, out) for r in chosen]
    without = sum(r["invoices"] for r in found if r["code"] is None)
    if without:
        out.notes.append(f"{_count(without, 'invoice')} without a code.")
    _company_wide(ask, out, "Tax figures")
    out.figures = {
        "codes": sum(1 for r in out.rows if r["code"]),
        "taxable_paise": sum(r["taxable_paise"] for r in out.rows),
        "tax_paise": sum(r["tax_paise"] for r in out.rows),
    }
    out.summary = f"{_count(out.figures['codes'], 'HSN / SAC code')} on the vendors' invoices."
    return out


def project_summary(ask: Ask) -> Answer:
    out = Answer(
        "",
        columns=[
            ("project", "Project", "text"),
            ("tender_value_paise", "Tender", "paise"),
            ("capex_budget_paise", "Budget", "paise"),
            ("asked_paise", "Asked for, not ordered", "paise"),
            ("committed_paise", "Ordered", "paise"),
            ("received_paise", "Received", "paise"),
            ("remaining_paise", "Left", "paise"),
            ("late_orders", "Late orders", "integer"),
        ],
    )
    orders = ask.rows("orders")
    if orders is None:
        out.without("orders")
    late: dict[str, int] = {}
    for o in orders or []:
        due = str(o["delivery_due"] or "")[:10]
        if o["status"] in ("issued", "acknowledged") and due and due < ask.today.isoformat():
            late[str(o["project_id"])] = late.get(str(o["project_id"]), 0) + 1
    for p in ask.rows("project_money") or []:
        row = {**_cols(p, out), "project_id": p["project_id"]}
        row["late_orders"] = None if orders is None else late.get(str(p["project_id"]), 0)
        out.rows.append(row)
    left = [r["remaining_paise"] for r in out.rows if r["remaining_paise"] is not None]
    over = sum(1 for v in left if v < 0)
    out.figures = {
        "projects": len(out.rows),
        "over_budget": over,
        "left_paise": sum(left) if left else None,
        "late_orders": None if orders is None else sum(late.values()),
    }
    out.notes.append("Values are without GST. Empty means the project has no approved budget.")
    out.summary = f"{_count(len(out.rows), 'project')}; {over} over the approved budget."
    return out


def _q(
    id_: str, text: str, needs: tuple[str, ...], pattern: str, answer: Callable[[Ask], Answer]
) -> Question:
    return Question(id_, text, needs, re.compile(pattern, re.IGNORECASE), answer)


QUESTIONS: tuple[Question, ...] = (
    _q(
        "pending_procurement",
        "Which materials are pending procurement?",
        ("requisitions",),
        r"pending.*\b(procure\w*|materials?|requisitions?)\b|\bmaterials?\b.*\bpending"
        r"|\bnot (yet )?(been )?(ordered|procured)\b|\bopen requisitions?\b",
        pending_procurement,
    ),
    _q(
        "over_capex",
        "Which items are exceeding their CAPEX budget?",
        ("rfqs", "comparison"),
        r"\b(over|above|exceed\w*)\b.*\b(capex|budget)\b|\b(capex|budget)\b.*\bexceed\w*"
        r"|\bover.?budget\b",
        over_capex,
    ),
    _q(
        "lowest_landed",
        "Which vendor has offered the lowest landed cost?",
        ("rfqs", "comparison"),
        r"\b(lowest|cheapest|landed|l1)\b",
        lowest_landed,
    ),
    _q(
        "late_deliveries",
        "Which vendors have delayed deliveries?",
        ("orders",),
        r"\bdelay\w*|\blate\b|\boverdue (deliver\w*|orders?|pos?)\b|\bdeliver\w* overdue\b",
        late_deliveries,
    ),
    _q(
        "savings",
        "What is our total procurement savings?",
        ("capex_plans",),
        r"\bsavings?\b",
        savings,
    ),
    _q(
        "urgent",
        "Which urgent materials need immediate attention?",
        ("requisitions",),
        r"\b(urgent|critical|immediate|attention)\b",
        urgent,
    ),
    _q(
        "market_rates",
        "What is the current market benchmark for steel?",
        ("market_rates",),
        r"\bbenchmarks?\b|\bmarket\b|\bprice ind(ex|ices)\b",
        market_rates,
    ),
    _q(
        "no_quotations",
        "Which items have not received quotations?",
        ("rfqs", "rfq_vendors", "quote_counts"),
        r"\b(not|no|without|missing|awaiting|pending)\b.*\bquot\w*|\bquot\w*.*\b(pending|missing|not)\b",
        no_quotations,
    ),
    _q(
        "unacknowledged_orders",
        "Which POs are pending acknowledgement?",
        ("orders",),
        r"\b(un)?acknowledg\w*",
        unacknowledged,
    ),
    _q(
        "approvals",
        "Which approvals are waiting?",
        ("approvals",),
        r"\bapprovals?\b|\bwaiting for me\b",
        approvals,
    ),
    _q(
        "committed",
        "How much have we committed on each project?",
        ("committed",),
        r"\bcommit(ted|ments?)\b",
        committed,
    ),
    _q(
        "bulk_orders",
        "How much of each bulk order has been called off?",
        ("bulk_orders",),
        r"\bbulk\b|\bcall(ed)?.?offs?\b",
        bulk_orders,
    ),
    _q(
        "bills",
        "Which vendor bills are unpaid or overdue?",
        ("bills",),
        r"\b(bills?|payables?|outstanding|dues|unpaid)\b",
        bills,
    ),
    _q(
        "invoices",
        "Which invoices need action or fail the three-way match?",
        ("invoices",),
        r"\binvoices?\b|\b(three|3).?way\b|\bmismatch\w*",
        invoices,
    ),
    _q(
        "actual_spend",
        "How much have we actually spent on each project?",
        ("invoices",),
        r"\b(spent|spend|spending)\b",
        actual_spend,
    ),
    _q(
        "gst",
        "How much GST credit is at risk, and with which vendors?",
        ("gst_vendors",),
        r"\b(gst|itc|gstr\w*)\b",
        gst,
    ),
    _q(
        "stock",
        "What stock do we hold, and what is running low?",
        ("stock",),
        r"\b(stock|inventory|on hand|reorder)\b",
        stock,
    ),
    _q(
        "expected_deliveries",
        "What material is still to be delivered?",
        ("deliveries",),
        r"\bto (be delivered|arrive|come)\b|\b(expected|pending|upcoming) deliver\w*",
        expected,
    ),
    _q(
        "service_orders",
        "How much of each service order has been billed?",
        ("service_orders",),
        r"\b(service|work) orders?\b|\bcontractors?\b",
        service_orders,
    ),
    _q(
        "negotiations",
        "Which negotiations are going on?",
        ("negotiations",),
        r"\bnegotiat\w*|\bauctions?\b",
        negotiations,
    ),
    _q(
        "to_procure",
        "Which planned materials are due to be procured?",
        ("plan",),
        r"\bplanned materials?\b|\bprocurement plan\b|\bdue to be procured\b",
        to_procure,
    ),
    _q(
        "forecast",
        "What is the purchase forecast for the next year?",
        ("forecast",),
        r"\b(forecast|predict\w*|projection|next year)\b",
        forecast,
    ),
    _q(
        "vendor_performance",
        "Which vendors perform best?",
        ("vendor_scores",),
        r"\b(best|top|worst)\b.*\bvendors?\b|\bvendors?\b.*\b(perform\w*|scores?)\b",
        vendor_performance,
    ),
    _q(
        "past_purchases",
        "What did we buy last year, and from which vendors?",
        ("purchases",),
        r"\b(purchased|bought|buy|last year|previous years?|last quarter|previous quarter)\b",
        past_purchases,
    ),
    _q(
        "assets",
        "What assets do we own, and what are they worth now?",
        ("assets",),
        r"\b(assets?|depreciation|machinery|book value)\b",
        assets,
    ),
    _q(
        "due_this_week",
        "What has to be paid this week?",
        ("bills",),
        r"\bthis week\b|\bnext (7|seven) days\b|\bdue (soon|in 7 days)\b",
        due_this_week,
    ),
    _q(
        "hsn_codes",
        "How much tax is under each HSN code?",
        ("hsn_codes",),
        r"\b(hsn|sac)\b",
        hsn_codes,
    ),
    _q(
        "project_summary",
        "How is each project doing?",
        ("project_money",),
        r"\bhow (is|are)\b.*\bprojects?\b|\bprojects? (summary|status|overview)\b"
        r"|\bsummary of\b",
        project_summary,
    ),
)
BY_ID = {q.id: q for q in QUESTIONS}


# -- what is asked and cannot be answered yet, and why ----------------------------------------

# Empty today: everything the reference screen suggests now has an answer.
ABSENT: dict[str, tuple[re.Pattern[str], str]] = {}

# An instruction is never answered as if it were a question, even when it also mentions
# something the assistant could have looked up. A few can be prepared for the person to
# confirm (`actions.py`); the rest are refused.
INSTRUCTION = re.compile(
    r"^\W*(please\s+|kindly\s+|can you\s+|could you\s+)*"
    r"(approve|reject|send|issue|release|award|cancel|pay|create|raise|delete|remind|notify"
    r"|chase|place|order|draft|prepare|tell\s+(the\s+)?(engineer\w*|project team))\b"
    r"(?!\s+(date|status|value|number)s?\b)",
    re.IGNORECASE,
)
