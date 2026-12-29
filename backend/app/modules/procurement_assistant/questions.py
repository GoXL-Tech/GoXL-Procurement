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
            ("orders", "Purchase orders", "integer"),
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
    out.notes.append("Committed is the value of orders placed, with GST. It is not money spent.")
    out.summary = (
        f"{_count(out.figures['orders'], 'purchase order')} placed on"
        f" {_count(len(out.rows), 'project')}."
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
        ],
    )
    for p in ask.rows("capex_plans") or []:
        out.rows.append({k: p[k] for k, _, _ in out.columns if k != "project"})
        out.rows[-1]["project_id"] = p["project_id"]
    out.figures = {"planned_saving_paise": sum(r["planned_saving_paise"] or 0 for r in out.rows)}
    out.not_available.append({"id": "savings_achieved", "reason": ABSENT["savings_achieved"][1]})
    out.summary = (
        f"The saving planned on {_count(len(out.rows), 'project')}. The saving actually"
        " achieved is not recorded."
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
    asked = {_SAME.get(w, w) for w in re.findall(r"[a-z]+", ask.text.lower())} - _COMMON
    cards = found["materials"]
    named = [
        c
        for c in cards
        if asked & (set(re.findall(r"[a-z]+", f"{c['name']} {c['group']}".lower())) - _COMMON)
    ]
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
)
BY_ID = {q.id: q for q in QUESTIONS}


# -- what is asked and cannot be answered yet, and why ----------------------------------------

ABSENT: dict[str, tuple[re.Pattern[str] | None, str]] = {
    "savings_achieved": (
        None,
        "The saving achieved against tender rates is not recorded anywhere. Only the saving"
        " planned on a project's CAPEX plan is.",
    ),
    "actual_spend": (
        re.compile(r"\b(spent|spend|purchased|bought)\b", re.IGNORECASE),
        "What has actually been spent is not connected to the assistant yet. It can tell you"
        " what has been committed on purchase orders.",
    ),
    "bills": (
        re.compile(r"\b(bills?|invoices?|payables?|outstanding|dues?|unpaid)\b", re.IGNORECASE),
        "Bills, invoices and payments are not connected to the assistant yet.",
    ),
    "gst": (
        re.compile(r"\b(gst|itc|gstr\w*|hsn)\b", re.IGNORECASE),
        "GST verification is not connected to the assistant yet.",
    ),
    "stock": (
        re.compile(
            r"\b(stock|inventory|on hand|assets?|depreciation|reusable|reorder)\b", re.IGNORECASE
        ),
        "Stock and assets are not connected to the assistant yet.",
    ),
    "forecast": (
        re.compile(r"\b(forecast|predict\w*|projection|next year|last year)\b", re.IGNORECASE),
        "Past purchases and the forecast are not connected to the assistant yet.",
    ),
    "vendor_performance": (
        re.compile(r"\b(best|top|worst)\b.*\bvendors?\b|\bvendors?\b.*\bperform\w*", re.IGNORECASE),
        "Vendor scores are not connected to the assistant yet.",
    ),
}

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
