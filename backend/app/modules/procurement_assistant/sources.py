"""What the assistant may read, and the one gate every read goes through.

The rule this module lives under is that it must **never show a person what they are not
allowed to see**. The public functions it reads scope their rows to the person's projects,
but whether the person may open that module's screen at all is usually checked in the
module's own route, which a call from here does not pass. So the check is made here,
before every read, from two things the composition root registers beside each reader:

- the **licence** the owning module needs, and
- the **permissions** its own screen accepts (any one of them).

A source that is closed answers `None`, and nothing says whether the licence or the
permission was missing: an unlicensed module is never disclosed (ADR-0013).

`Reads` is the only way the questions reach a source, and it holds the asker's own
principal. There is no other principal here to borrow.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.core.principal import Principal
from app.platform.entitlements.public import available_capabilities

SOURCES = (
    "projects",  # platform: the projects this person may see
    "requisitions",  # requisitions: what has been asked for, with its status
    "rfqs",  # rfq: the RFQs, with their status
    "rfq_vendors",  # rfq: who was invited to one RFQ
    "quote_counts",  # quotations: live quotes per RFQ
    "comparison",  # quotations: one RFQ's comparative statement
    "orders",  # purchase_orders: the orders, with their status and delivery date
    "committed",  # purchase_orders: committed value per project
    "vendor_names",  # vendors: a vendor's name by its id
    "capex_plans",  # capex: each project's plan
    "approvals",  # workflow: approvals open, scoped as the inbox is
    "market_rates",  # market_rates: official indices of the followed materials
    "bulk_orders",  # bulk_orders: allocated, called off and balance per site
    "bills",  # payables: every unpaid bill of the company
    "gst_vendors",  # payables: GST compliance and credit at risk per vendor
    "invoices",  # invoices: purchase invoices, with the three-way match
    "stock",  # inventory: stock lines of the stores this person may see
    "deliveries",  # receiving: ordered material still to come
    "service_orders",  # service_orders: work orders, billed and paid
    "negotiations",  # negotiation: rounds on the RFQs this person may see
    "forecast",  # reporting: the 12-month purchase forecast
    "vendor_scores",  # reporting: the vendor score report
    "savings_achieved",  # reporting: saving against tender rates per project
    "purchases",  # reporting: every purchase on record, imported or ordered here
    "assets",  # inventory: the asset register with book values
    "hsn_codes",  # payables: value, tax and safe credit per HSN / SAC
    "project_money",  # capex: each project from tender to what is left
    "plan",  # planner: planned materials and when their RFQ must go out
)


@dataclass(frozen=True)
class Source:
    read: Callable[..., Any]
    capability: str | None  # None: a platform module, always installed
    permissions: frozenset[str]  # any one opens it; empty: the read is personal already


_registered: dict[str, Source] = {}


def register(
    name: str,
    read: Callable[..., Any],
    *,
    capability: str | None,
    permissions: frozenset[str] | set[str],
) -> None:
    """Wire one source. An unknown name is refused rather than ignored, because a typo
    would show as a question nobody can ever ask."""
    if name not in SOURCES:
        raise ValueError(f"unknown assistant source {name!r}")
    _registered[name] = Source(read, capability, frozenset(permissions))


def unregister(name: str) -> None:
    _registered.pop(name, None)


def wired() -> dict[str, Source]:
    return dict(_registered)


class Reads:
    """One person's reads, for the length of one request."""

    def __init__(self, db: Session, actor: Principal) -> None:
        self.db, self.actor = db, actor
        self._licensed = available_capabilities(db, actor.org_id)

    def open(self, name: str) -> bool:
        if name not in SOURCES:
            raise ValueError(f"unknown assistant source {name!r}")
        source = _registered.get(name)
        if source is None:
            return False
        if source.capability is not None and source.capability not in self._licensed:
            return False
        return not source.permissions or bool(source.permissions & self.actor.permissions)

    def get(self, name: str, *args: Any) -> Any:
        """The source's own answer, or `None` where this person may not have one."""
        if not self.open(name):
            return None
        try:
            return _registered[name].read(self.db, self.actor, *args)
        except NotAvailable:
            return None
