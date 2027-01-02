"""Where the roll-up gets its numbers, and what it must say it cannot get.

`analytics` owns no tables and computes nothing of its own. Every figure comes from the
module that owns it, through that module's **public interface**. Nothing here reads
another module's tables, and nothing here keeps a copy of another module's numbers: a
dashboard that stored its own totals would drift from the records it claims to summarise.

The readers are **registered at start-up** (`app.main.wire_analytics`) rather than
imported, for one reason: a dashboard must not force a company to license every module it
can show. A module that is not installed registers nothing, its panels are absent, and
`not_available` says which module would have to be there. That is also why
`analytics.manifest.depends_on` is empty.

`ABSENT` is the other half of the contract. Every figure the two screens show in the
reference and this module cannot produce has an entry here saying **why** - not built, not
published, or an unanswered rule - and that entry is served to the screen. A dashboard
that quietly drops a number it cannot compute is worse than one that says it is missing:
a zero in a budget column reads as "nothing committed", when the truth is "nobody has
built it".
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# -- the readers ------------------------------------------------------------------------

READERS = (
    "projects",  # platform: the projects this person may see
    "capex_plans",  # capex: tender value, approved CAPEX, planned saving
    "tender_risk",  # capex: tender conditions by the risk a person set
    "requisitions",  # requisitions: counts and values per project and department
    "awaiting_rfq",  # requisitions: approved, not yet sent to RFQ
    "rfqs",  # rfq: the RFQs this person may see, with their status
    "quote_counts",  # quotations: live quotes per RFQ
    "po_counts",  # purchase_orders: live, awaiting acknowledgement, overdue
    "po_committed",  # purchase_orders: committed value per project and month
    "openings",  # capex: what each project had bought before this system was used
    "called_off",  # bulk_orders: requisitions answered by a call-off, with its order
    "po_listing",  # purchase_orders: orders, for per-project and due-date counts
    "departments",  # platform: a project's departments and their CAPEX shares
    "vendors",  # vendors: this company's vendors and their relationship status
    "sourcing_rules",  # platform: how many quotations this company compares
    "approvals",  # workflow: approvals open, counted and valued, scoped as the inbox is
    "approvals_mine",  # workflow: how many wait for this one person (O-11)
    "approvals_listed",  # workflow: those waiting for this one person, by record
    # Each of these also needs the owning screen's own permission (`wire_analytics`): most
    # are company-wide there, and the dashboard permission alone must not open them.
    "invoices",  # invoices: purchase invoices with their status
    "invoice_match",  # invoices: one invoice against its order and receipts, as of now
    "payables",  # payables: unpaid, overdue and accrued bills
    "service_orders",  # service_orders: work orders, billed and waiting
    "stock",  # inventory: stock and asset totals
    "negotiations",  # negotiation: rounds and what they saved
    "performance",  # reporting: savings, vendor delivery and cycle time
    "savings",  # reporting: the saving alone, also for whoever awards quotations
    "past_purchases",  # reporting: what was bought each year
    "plan",  # planner: planned materials and when their RFQ must go out
    "charts",  # reporting: L1/L2/L3 prices, best vendors, days per buying stage
    # The records behind the Dashboard's lists and boards (`desk.py`).
    "requisition_list",  # requisitions: the ones this person may open
    "rfq_list",  # rfq: the ones this person may open
    "rfq_vendors",  # rfq: who was invited
    "comparison",  # quotations: one RFQ's quotes against its tender and CAPEX rates
    "quoted_vendors",  # quotations: who has answered
    "award_statuses",  # quotations: awards waiting for approval or approved
    "order_list",  # purchase_orders: the ones this person may open
    "order_lines",  # purchase_orders: what each order asks for
    # Department Views and its store page (`places.py`).
    "store_list",  # inventory: the stores this person may see, with who runs each
    "stock_lines",  # inventory: what those stores hold
    "store_receipts",  # receiving: one store's goods receipts
    "store_requests",  # requisitions: as requisition_list, also for whoever keeps a store
    "items",  # materials: code, HSN and category of each material
)

_registered: dict[str, Callable[..., Any]] = {}


def register(name: str, reader: Callable[..., Any]) -> None:
    """Wire one reader. Unknown names are refused rather than silently ignored, because a
    typo would show as a permanently absent panel."""
    if name not in READERS:
        raise ValueError(f"unknown analytics reader {name!r}")
    _registered[name] = reader


def unregister(name: str) -> None:
    _registered.pop(name, None)


def reader(name: str) -> Callable[..., Any] | None:
    if name not in READERS:
        raise ValueError(f"unknown analytics reader {name!r}")
    return _registered.get(name)


def wired() -> tuple[str, ...]:
    return tuple(n for n in READERS if n in _registered)


# -- what cannot be shown, and why ------------------------------------------------------

# One sentence for both reasons: which of the two it is would tell a person what the company
# has or has not bought.
ASK = " It is shown when the company uses that module and you may open its screen."

ABSENT: dict[str, str] = {
    "actual_spend": (
        "What was invoiced and paid, from Purchase Invoices. It is not shown as 'committed',"
        " which is an order placed." + ASK
    ),
    "savings_achieved": (
        "Saving achieved against tender rates, from Reports & Analytics. It needs a tender"
        " rate on the materials ordered; the **planned** saving is on the CAPEX plan." + ASK
    ),
    "committed_by_department": (
        "Committed value per department, from the requisition behind each purchase order." + ASK
    ),
    "overdue_to_procure": (
        "Planned materials past the date to send their RFQ, and the liquidated damages that"
        " could follow, from the AI Procurement Planner. It needs materials in the plan." + ASK
    ),
    "cycle_time": (
        "Average days per buying stage, from Reports & Analytics. It needs records that have"
        " passed a stage." + ASK
    ),
    "vendor_performance": (
        "Vendor scores and on-time percentage, from Reports & Analytics. They need orders"
        " that have been delivered or have fallen due." + ASK
    ),
    "pending_approvals": (
        "Approvals waiting, their value, and the person they wait for. `workflow` owns"
        " the figure and publishes it (`approvals_summary`, `waiting_for`, O-11,"
        " answered 11 Dec 2026), so this is named only where that reader is not wired -"
        " an installation without the approval engine. Which approver holds each one is"
        " still not published: the box counts, it does not name people."
    ),
    "invoices": (
        "Invoices to verify, three-way-match failures and what is ready to pay, from"
        " Purchase Invoices." + ASK
    ),
    "service_order_accrual": (
        "Service orders and what is billed on them, from Service Orders." + ASK
    ),
    "payables": (
        "Unpaid and overdue bills and what is delivered but not invoiced, from Bills &"
        " Payables." + ASK
    ),
    "negotiations": ("Negotiation rounds and what they saved, from Negotiation & Auction." + ASK),
    "stock_on_hand": ("Stock and asset totals, from Inventory & Assets." + ASK),
    "price_distribution": (
        "L1 / L2 / L3 landed rates as a share of the tender rate, from Reports & Analytics."
        " It needs an RFQ with two quotes and a tender rate on its material." + ASK
    ),
    "purchase_history": ("What was bought in each year, from Past Data & Forecast." + ASK),
    "project_health": (
        "A red / amber / green health mark per project. No rule says what makes a project"
        " red, and the reference prototype decides it with a formula of its own; a"
        " traffic light invented here would be read as the company's own judgement."
    ),
}


def absences(*keys: str) -> list[dict[str, str]]:
    """The named absences, as a screen can show them. An unknown key is a programming
    error, not an empty row."""
    return [{"id": key, "reason": ABSENT[key]} for key in keys]
