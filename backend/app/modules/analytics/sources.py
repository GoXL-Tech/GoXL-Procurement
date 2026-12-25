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
    "po_listing",  # purchase_orders: orders, for per-project and due-date counts
    "departments",  # platform: a project's departments and their CAPEX shares
    "vendors",  # vendors: this company's vendors and their relationship status
    "sourcing_rules",  # platform: how many quotations this company compares
    "approvals",  # workflow: approvals open, counted and valued, scoped as the inbox is
    "approvals_mine",  # workflow: how many wait for this one person (O-11)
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

ABSENT: dict[str, str] = {
    "actual_spend": (
        "What was actually received and invoiced, in money. `receiving` records material"
        " receipts but publishes accepted **quantity** per purchase-order line and no"
        " value, and invoices are not built, so nothing here is money spent -"
        " 'committed' is an order placed."
    ),
    "savings_achieved": (
        "Saving achieved against tender rates. Only the **planned** saving is recorded,"
        " on the CAPEX plan; comparing every awarded rate with its tender rate needs an"
        " aggregate `quotations` does not publish (it publishes one comparison per RFQ)."
    ),
    "committed_by_department": (
        "Committed value per department. A purchase order carries its project, not a"
        " department, and no module publishes the department behind an order."
    ),
    "overdue_to_procure": (
        "Items past their release-RFQ-by date, and the liquidated-damage exposure that"
        " follows. No lead time or need-by date is recorded anywhere in this system:"
        " where lead times come from is BRG-C1 and the release-by rule is BRG-C3, both"
        " unanswered. The procurement schedule itself is the AI Procurement Planner."
    ),
    "cycle_time": (
        "Average days per procurement stage against a target. No target is recorded for"
        " any stage; the reference prototype carries its targets as fixed numbers in its"
        " own code, and copying them would be inventing this company's service levels."
    ),
    "vendor_performance": (
        "Vendor score and on-time percentage. Nothing in this system records either:"
        " `vendors` keeps a relationship and its eligibility, not a rating."
    ),
    "pending_approvals": (
        "Approvals waiting, their value, and the person they wait for. `workflow` owns"
        " the figure and publishes it (`approvals_summary`, `waiting_for`, O-11,"
        " answered 11 Dec 2026), so this is named only where that reader is not wired -"
        " an installation without the approval engine. Which approver holds each one is"
        " still not published: the box counts, it does not name people."
    ),
    "invoices": (
        "Invoices to verify, three-way-match failures and what is ready for payment."
        " Material receipts are recorded from 9 Dec, but the three-way match and invoice"
        " registration are not built, so none of these figures exists yet."
    ),
    "service_order_accrual": (
        "Service orders, bills and what is accrued but unpaid. `service_orders`"
        " publishes only its capability, so none of those figures is readable."
    ),
    "negotiations": "Negotiation rounds. There is no negotiation module.",
    "stock_on_hand": (
        "Stock and asset totals. `inventory` publishes availability for one item at a"
        " time, not a total for a store or a project."
    ),
    "price_distribution": (
        "L1 / L2 / L3 landed rates as a share of the tender rate. `quotations`"
        " publishes a comparison per RFQ; a distribution across RFQs is not published."
    ),
    "purchase_history": (
        "Previous years' purchases. They are held by `reporting`, which publishes no"
        " series; the monthly figures here are only the orders this system has issued."
    ),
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
