"""Dashboard (screen 2) and CEO Summary (screen 3): a read-only roll-up, and nothing else.

This module writes nothing, owns no table and keeps no copy of anybody's numbers. Every
figure is fetched, when the screen is asked for, from the module that owns it through that
module's public interface (`sources.py`). Two consequences are deliberate:

* **A number is either real or named as missing.** Where the owning module does not
  publish a figure, or nobody has built the thing that would produce it, the panel is left
  out and `not_available` says which figure and why (`sources.ABSENT`). No panel is filled
  with a zero, an estimate or a figure of a different kind standing in for the one asked
  for - a budget column showing zero committed reads as "nothing bought", which is a lie
  when the truth is "this figure is not to be had".
* **Committed is not spent.** `committed` is the value of purchase orders placed. `spend` is
  what vendors have invoiced and accounts has accepted, and the two are never mixed.

The four dashboards are the reference prototype's four, and so is the mapping from a
person's designation to the one they land on (`ROLE_VIEW`, taken from its `viewOf`): the
Super Admin and the Project Manager see the management dashboard, Procurement the
procurement one, Engineering and a Department Head the engineering one, Accounts the
finance one. Each person sees their own dashboard only; a Super Admin may open all four
(founder, 31 Dec 2026). The lists and boards behind the boxes are in `desk.py`.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.principal import Principal
from app.modules.analytics import sources
from app.modules.analytics.desk import Desk
from app.platform.access.public import SUPER_ADMIN, user_roles

MODULE = "analytics"
CAPABILITY = "analytics.dashboard"
METHOD = "deterministic"

MANAGEMENT = "management"
PROCUREMENT = "procurement"
ENGINEERING = "engineering"
FINANCE = "finance"
VIEWS = (MANAGEMENT, PROCUREMENT, ENGINEERING, FINANCE)

# The reference prototype's own `viewOf` map, designation for designation.
ROLE_VIEW = {
    SUPER_ADMIN: MANAGEMENT,
    "project_manager": MANAGEMENT,
    "procurement_manager": PROCUREMENT,
    "procurement_officer": PROCUREMENT,
    "engineering_head": ENGINEERING,
    "engineering_officer": ENGINEERING,
    "engineer_in_charge": ENGINEERING,
    "department_head": ENGINEERING,
    "accounts_finance": FINANCE,
}
DEFAULT_VIEW = MANAGEMENT

DELIVERY_SOON_DAYS = 10
FULL_SHARE_BP = 10_000


# -- reading the sources ----------------------------------------------------------------


def _call(name: str, *args: Any, **kwargs: Any) -> Any:
    """Read one source, or `None` if there is no figure to be had.

    `None` covers both ways a figure can be missing, because to a read-only roll-up they
    are the same thing: the module that owns it is not installed (nothing registered a
    reader), or it is installed and this company has not licensed it, in which case the
    owning module refuses the read with `NotAvailable`. Neither may take the whole screen
    down with it, and neither becomes a zero: the panel is left out.
    """
    fn = sources.reader(name)
    if fn is None:
        return None
    try:
        return fn(*args, **kwargs)
    except NotAvailable:
        return None


def _projects(db: Session, actor: Principal) -> list[dict[str, Any]]:
    rows = _call("projects", db, actor)
    return list(rows or ())


DAYS_IN_MONTH = 30.4  # the duration is held in months; the reference counts them so


def _elapsed_bp(project: dict[str, Any], today: dt.date) -> int | None:
    """How much of the project's own duration has passed, in basis points.

    A project with no start date or no duration has no elapsed figure - not 0%, which
    would read as "it has not started".
    """
    start = project.get("start_date")
    months = project.get("duration_months")
    if not start or not months:
        return None
    start_date = dt.date.fromisoformat(str(start))
    days = (today - start_date).days
    total = int(months) * DAYS_IN_MONTH
    if total <= 0:
        return None
    return max(0, min(FULL_SHARE_BP, round(days * FULL_SHARE_BP / total)))


def _share_bp(part: int, whole: int) -> int | None:
    return None if whole <= 0 else round(part * FULL_SHARE_BP / whole)


def _in_scope(by_project: dict[str, Any], projects: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep only the rows of the projects this person may see. A source that is keyed by
    project but does not take a principal (`capex.plans`, `capex.tender_risk_counts`) is
    the whole company's; the scope is the listing the projects module gave."""
    ids = {str(p["id"]) for p in projects}
    return {pid: row for pid, row in by_project.items() if pid in ids}


def _risk(db: Session, projects: list[dict[str, Any]]) -> dict[str, Any]:
    return _in_scope(_call("tender_risk", db) or {}, projects)


# -- the company's figures --------------------------------------------------------------


def _only(project_id: uuid.UUID | None) -> dict[str, uuid.UUID]:
    """What to tell a reader when the screen is narrowed to one project."""
    return {} if project_id is None else {"project_id": project_id}


def _money(
    db: Session,
    actor: Principal,
    projects: list[dict[str, Any]],
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Approved CAPEX and what has been committed against it, per project and in total.

    `capex.plans` is every plan in the company, so it is narrowed here to the projects
    this person is on - the scope `projects.listing` already applied. A roll-up must not
    be the one screen that shows somebody a project they may not open.
    """
    plans = _in_scope({str(p["project_id"]): p for p in (_call("capex_plans", db) or ())}, projects)
    committed = _call("po_committed", db, actor, **_only(project_id)) or {}
    per_project = {str(row["project_id"]): row for row in committed.get("projects", ()) if row}
    return {
        "plans": plans,
        "committed": per_project,
        "by_month": list(committed.get("by_month", ())),
        "capex_total": sum(int(p["capex_budget_paise"]) for p in plans.values()),
        "tender_total": sum(int(p["tender_value_paise"]) for p in plans.values()),
        "planned_saving_total": sum(int(p["planned_saving_paise"]) for p in plans.values()),
        "openings": _call("openings", db, actor) or {},
        "committed_total": int(committed.get("total_committed_paise", 0)) if committed else None,
        "has_plans": bool(plans),
        "has_committed": bool(committed),
    }


def _rfq_counts(
    db: Session, actor: Principal, rows: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    """An RFQ stays `open` after its award and while its rates are negotiated; neither is
    counted as open here: it is no longer collecting quotations."""
    rfqs = _call("rfqs", db, actor) if rows is None else rows
    if rfqs is None:
        return None
    rfqs = list(rfqs)
    open_rfqs = [r for r in rfqs if r.get("status") == "open" and not r.get("in_negotiation")]
    awards = _call("award_statuses", db, [uuid.UUID(str(r["id"])) for r in open_rfqs]) or {}
    open_rfqs = [r for r in open_rfqs if str(r["id"]) not in awards]
    ready: int | None = None
    quote_counts = _call("quote_counts", db, [uuid.UUID(str(r["id"])) for r in open_rfqs])
    if quote_counts is not None:
        rules = _call("sourcing_rules", db, actor.org_id)
        # The company's own rule for how many quotations it compares, never a fixed 2.
        minimum = int(getattr(rules, "min_quotations", 0) or 0) if rules is not None else None
        if minimum:
            ready = sum(1 for r in open_rfqs if int(quote_counts.get(str(r["id"]), 0)) >= minimum)
    return {
        "total": len(rfqs),
        "open": len(open_rfqs),
        "awarded": len(awards),
        "ready_to_compare": ready,
        "min_quotations": minimum if quote_counts is not None else None,
    }


def _po_counts(orders: list[dict[str, Any]]) -> dict[str, int]:
    """The same four counts `purchase_orders` gives, for the orders of a narrowed screen."""
    live = [o for o in orders if o["status"] in ("issued", "acknowledged")]
    return {
        "live": len(live),
        "live_value_paise": sum(int(o["total_paise"]) for o in live),
        "awaiting_acknowledgement": sum(1 for o in live if o["status"] == "issued"),
        "overdue": sum(1 for o in live if o["overdue"]),
    }


def _po_summary(
    db: Session,
    actor: Principal,
    orders: list[dict[str, Any]] | None = None,
    *,
    narrowed: bool = False,
) -> dict[str, Any] | None:
    if orders is None:
        orders = _call("po_listing", db, actor)
    if narrowed and orders is not None:
        counts: dict[str, Any] | None = _po_counts(orders)
    else:
        counts = _call("po_counts", db, actor)
    if counts is None:
        return None
    out = dict(counts)
    if orders is not None:
        today = dt.date.today()
        soon = today + dt.timedelta(days=DELIVERY_SOON_DAYS)
        rows = [o for o in orders if o.get("status") in ("issued", "acknowledged")]
        out["due_within_days"] = DELIVERY_SOON_DAYS
        out["due_soon"] = sum(
            1
            for o in rows
            if o.get("delivery_due")
            and today <= dt.date.fromisoformat(str(o["delivery_due"])) <= soon
        )
        late: dict[str, int] = {}
        for order in rows:
            if order.get("overdue"):
                late[str(order["project_id"])] = late.get(str(order["project_id"]), 0) + 1
        out["late_by_project"] = late
    return out


def _requisition_summary(
    db: Session, actor: Principal, project_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    summary = _call("requisitions", db, actor)
    if summary is None:
        return None
    projects = [
        p
        for p in summary.get("projects", ())
        if project_id is None or str(p["project_id"]) == str(project_id)
    ]
    return {
        "projects": projects,
        "departments": list(summary.get("departments", ())),
        "raised": sum(int(p["raised"]) for p in projects),
        "awaiting_approval": sum(int(p["awaiting_approval"]) for p in projects),
        "approved": sum(int(p["approved"]) for p in projects),
        "rejected": sum(int(p["rejected"]) for p in projects),
        "approved_value_paise": sum(int(p["approved_value_paise"]) for p in projects),
    }


def _awaiting_rfq(db: Session, actor: Principal) -> int | None:
    rows = _call("awaiting_rfq", db, actor)
    return None if rows is None else len(list(rows))


def _vendor_counts(db: Session, actor: Principal) -> dict[str, int] | None:
    refs = _call("vendors", db, actor.org_id)
    if refs is None:
        return None
    statuses = [getattr(r, "status", None) for r in refs.values()]
    return {
        "registered": len(statuses),
        "approved": sum(1 for s in statuses if s == "approved"),
    }


def _approvals(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID | None = None,
    subjects: set[str] | None = None,
) -> dict[str, Any] | None:
    """What is waiting for a decision, company-wide and for this one person (O-11).

    `workflow` scopes the summary exactly as it scopes the inbox: a person who may see
    every request gets the company's figure, anybody else gets the requests they raised,
    acted on, or can act on now. The "waiting for me" count is the person's own inbox,
    so the same box reads correctly for a Super Admin and for an engineer.

    It counts and values, and counts the open ones by the designation whose turn it is; it
    names nobody.
    """
    only: dict[str, Any] = dict(_only(project_id))
    if subjects is not None:
        only["subjects"] = subjects
    summary = _call("approvals", db, actor, **only)
    if summary is None:
        return None
    out = dict(summary)
    mine = _call("approvals_mine", db, actor, **only)
    if mine is not None:
        out["waiting_for_me"] = int(mine.get("count", 0))
        out["waiting_for_me_value_paise"] = int(mine.get("value_paise", 0))
        out["waiting_for_me_oldest_at"] = mine.get("oldest_at")
    return out


# -- figures that need their own screen's permission -------------------------------------


def _spend(
    db: Session, actor: Principal, projects_seen: int, project_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    """Purchase invoices accounts has accepted (verified, approved or paid), with GST. For
    the projects the invoice screen would show this person; Accounts sees every one."""
    invoices = _call("invoices", db, actor, **_only(project_id))
    if invoices is None or not (invoices or projects_seen):
        return None  # seeing no project is not "nothing spent"
    projects: dict[str, dict[str, int]] = {}
    months: dict[str, int] = {}
    for inv in invoices:
        if inv["status"] not in ("verified", "approved", "paid"):
            continue
        value = int(inv["total_paise"])
        row = projects.setdefault(str(inv["project_id"]), {"invoiced_paise": 0, "paid_paise": 0})
        row["invoiced_paise"] += value
        row["paid_paise"] += value if inv["status"] == "paid" else 0
        month = str(inv["invoice_date"])[:7]
        months[month] = months.get(month, 0) + value
    return {
        "invoiced_paise": sum(r["invoiced_paise"] for r in projects.values()),
        "paid_paise": sum(r["paid_paise"] for r in projects.values()),
        "by_month": [{"month": m, "invoiced_paise": v} for m, v in sorted(months.items())],
        "by_project": projects,
    }


def _invoices(invoices: list[dict[str, Any]] | None, projects_seen: int) -> dict[str, Any] | None:
    if invoices is None or not (invoices or projects_seen):
        return None  # seeing no project is not "nothing to pay"

    def box(status: str) -> dict[str, int]:
        rows = [i for i in invoices if i["status"] == status]
        return {"count": len(rows), "value_paise": sum(int(i["total_paise"]) for i in rows)}

    return {
        "to_verify": box("submitted"),
        "failed_match": box("mismatch"),
        "awaiting_payment_approval": box("verified"),
        "ready_to_pay": box("approved"),
    }


def _payables(
    db: Session, actor: Principal, project_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    found = _call("payables", db, actor, **_only(project_id))
    if found is None:
        return None
    # The vendor and project breakdowns stay on their own screen.
    return {k: v for k, v in found.items() if k not in ("by_project", "by_vendor")}


def _service_orders(orders: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    if orders is None:
        return None
    live = [o for o in orders if o["status"] in ("released", "acknowledged", "in_progress")]
    return {
        "live": len(live),
        "live_value_paise": sum(int(o["value_paise"]) for o in live),
        "live_billed_paise": sum(int(o["billed_paise"]) for o in live),
        "bills_waiting": sum(int(o["bills_waiting"]) for o in orders),
        "bills_in_finance": sum(int(o["bills_in_finance"]) for o in orders),
        "retention_held_paise": sum(int(o["retention_held_paise"]) for o in orders),
    }


def _negotiations(
    db: Session, actor: Principal, rfq_ids: set[str] | None = None
) -> dict[str, Any] | None:
    found = _call("negotiations", db, actor)
    if found is None or rfq_ids is None:
        return None if found is None else dict(found["counts"])
    rows = [n for n in found["negotiations"] if str(n["rfq_id"]) in rfq_ids]
    counts = {k: 0 for k in found["counts"]}
    for n in rows:
        counts[n["status"]] += 1
        counts["negotiated_saving_paise"] += int((n["final"] or {}).get("saving_paise") or 0)
    return counts


def _plan(
    db: Session, actor: Principal, project_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    """Nothing in the plan is not "nothing overdue", so then there is no box."""
    return _plan_of(_call("plan", db, actor, **_only(project_id)))


def _plan_of(found: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    counts = [c for c in found or () if c["items_in_plan"]]
    if not counts:
        return None
    exposures = [c["ld_exposure_paise"] for c in counts if c["ld_exposure_paise"] is not None]
    return {
        "items_in_plan": sum(c["items_in_plan"] for c in counts),
        "overdue_to_procure": sum(c["overdue_to_procure"] for c in counts),
        "due_soon": sum(c["due_soon"] for c in counts),
        "worst_delay_days": max(c["worst_delay_days"] for c in counts),
        "ld_exposure_paise": sum(exposures) if exposures else None,
    }


def _savings(
    performance: dict[str, Any] | None,
    openings: dict[str, dict[str, Any]],
    projects: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Saved against tender rates by the orders here and by those before this system."""
    if performance is None:
        return None
    live = performance["kpis"]["savings_vs_tender_paise"]
    by_project = {
        row["project"]: int(row["live_paise"])
        for row in performance["savings_by_project"]
        if row["live_paise"] is not None
    }
    before = {
        p["code"]: int(openings[str(p["id"])]["saving_paise"])
        for p in projects
        if str(p["id"]) in openings
    }
    if live is None and not before:
        return None
    for code, saving in before.items():
        by_project[code] = by_project.get(code, 0) + saving
    return {
        "achieved_paise": int(live or 0) + sum(before.values()),
        "by_project": by_project,
    }


def _vendors_perform(performance: dict[str, Any] | None) -> dict[str, Any] | None:
    if performance is None:
        return None
    on_time = performance["kpis"]["vendor_on_time_pct"]
    bands = performance["vendor_score_distribution"]
    if on_time is None and bands is None:
        return None
    return {"on_time_pct": on_time, "score_distribution": bands}


def _add(panels: dict[str, Any], **found: Any) -> tuple[str, ...]:
    """Draw the panels there are figures for; returns the names of those drawn."""
    drawn = {name: panel for name, panel in found.items() if panel is not None}
    panels.update(drawn)
    return tuple(drawn)


# Panel -> the absence it does away with.
SERVES = {
    "spend": "actual_spend",
    "savings": "savings_achieved",
    "vendor_performance": "vendor_performance",
    "procurement_plan": "overdue_to_procure",
    "past_purchases": "purchase_history",
    "price_distribution": "price_distribution",
    "cycle_time": "cycle_time",
    "top_vendors": "vendor_performance",
    "negotiations": "negotiations",
    "stock": "stock_on_hand",
    "invoices": "invoices",
    "payables": "payables",
    "service_orders": "service_order_accrual",
}


def _served(drawn: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(SERVES[name] for name in drawn if name in SERVES)


def _without(absent: tuple[str, ...], *served: str) -> tuple[str, ...]:
    """Drop the keys a reader did serve, so no figure is both shown and named as missing."""
    return tuple(key for key in absent if key not in served)


# -- the dashboard ----------------------------------------------------------------------


def views_for(db: Session, actor: Principal) -> tuple[str, ...]:
    """The dashboards this person may open: their designation's own, and all four for a
    Super Admin (founder, 31 Dec 2026)."""
    roles = set(user_roles(db, actor.user_id))
    if SUPER_ADMIN in roles:
        return VIEWS
    mine = {ROLE_VIEW[r] for r in roles if r in ROLE_VIEW}
    return tuple(v for v in VIEWS if v in mine) or (DEFAULT_VIEW,)


def default_view(db: Session, actor: Principal) -> str:
    """Which dashboard this person lands on, by the reference's own designation map. A
    person holding several designations gets the first in `VIEWS` order, so a Procurement
    Manager who is also an Engineer-in-charge is not quietly moved to engineering."""
    return views_for(db, actor)[0]


# Kept whole when the screen is narrowed to a category: a bill or a budget is not recorded
# against one, and stock and past purchases are not recorded against a project.
NOT_BY_CATEGORY = ("budget", "bills", "planner")


class _Asked:
    """One request for a dashboard: who asks, narrowed to what, and what was found."""

    def __init__(
        self,
        db: Session,
        actor: Principal,
        projects: list[dict[str, Any]],
        project_id: uuid.UUID | None,
        category: str | None,
    ) -> None:
        self.db, self.actor, self.projects = db, actor, projects
        self.project_id, self.category = project_id, category
        self.narrowed = project_id is not None or category is not None
        self.desk = Desk(
            db,
            actor,
            _call,
            codes={str(p["id"]): p["code"] for p in projects},
            project_id=str(project_id) if project_id else None,
            category=category,
        )
        self.panels: dict[str, Any] = {}
        self.served: tuple[str, ...] = ()

    def add(self, **found: Any) -> None:
        self.served += _served(_add(self.panels, **found))

    def absent(self, *keys: str) -> tuple[str, ...]:
        if self.project_id is not None:
            keys = _without(keys, "stock_on_hand", "purchase_history")
        return _without(keys, *self.served)

    # -- panels more than one dashboard shows

    def _subjects(self) -> set[str] | None:
        """What an approval of this category can be about: a requisition, an award, an
        invoice. `None` when every category is shown."""
        if self.category is None:
            return None
        rows = (self.desk.requisitions, self.desk.rfqs, self.invoices())
        return {str(r["id"]) for found in rows for r in found or ()}

    def approvals(self) -> None:
        found = _approvals(self.db, self.actor, self.project_id, self._subjects())
        if found is not None:
            self.panels["approvals"] = found
            self.served += ("pending_approvals",)

    def orders(self) -> dict[str, Any] | None:
        return _po_summary(self.db, self.actor, self.desk.orders, narrowed=self.narrowed)

    def invoices(self) -> list[dict[str, Any]] | None:
        found = _call("invoices", self.db, self.actor, **_only(self.project_id))
        return self.desk.invoices_of_category(found)

    def rfqs(self) -> dict[str, Any] | None:
        if self.desk.rfqs is None:
            return None
        return _rfq_counts(self.db, self.actor, self.desk.rfqs)

    def awaiting_rfq(self) -> int | None:
        waiting = self.desk.waiting_for_rfq
        if waiting is not None:
            return len(waiting)
        return None if self.narrowed else _awaiting_rfq(self.db, self.actor)

    def plan(self) -> dict[str, Any] | None:
        return _plan(self.db, self.actor, self.project_id)

    def performance(self) -> dict[str, Any] | None:
        found: dict[str, Any] | None = _call(
            "performance", self.db, self.actor, **_only(self.project_id)
        )
        return found

    def saved(self) -> dict[str, Any] | None:
        """The saving alone, which whoever awards quotations may see without the reports."""
        found: dict[str, Any] | None = _call(
            "savings", self.db, self.actor, **_only(self.project_id)
        )
        return found

    def savings(
        self, money: dict[str, Any], performance: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        return _savings(performance, money["openings"], self.projects)

    def spend(self) -> dict[str, Any] | None:
        return _spend(self.db, self.actor, len(self.projects), self.project_id)

    def of_company(self, name: str) -> Any:
        """A figure no project is recorded on: nothing to show once one is chosen."""
        return None if self.project_id is not None else _call(name, self.db, self.actor)

    def stock(self) -> dict[str, Any] | None:
        found = self.of_company("stock")
        return None if found is None else dict(found["kpis"])

    def money(self) -> dict[str, Any]:
        found = _money(self.db, self.actor, self.projects, self.project_id)
        if found["has_committed"]:
            self.panels["committed"] = {
                "committed_paise": found["committed_total"],
                "share_of_capex_bp": _share_bp(found["committed_total"] or 0, found["capex_total"]),
                "by_month": found["by_month"],
                "orders": sum(int(p["orders"]) for p in found["committed"].values()),
            }
        return found

    def by_project(
        self,
        money: dict[str, Any],
        pos: dict[str, Any] | None,
        spend: dict[str, Any] | None,
        savings: dict[str, Any] | None,
    ) -> None:
        if not self.projects:
            return
        rows = _project_rows(self.db, self.actor, self.projects, money, pos, spend, savings)
        received = self.desk.received_value() if self.category is None else {}
        for row in rows:
            ordered = row["committed_paise"] is not None
            before = money["openings"].get(row["project_id"], {}).get("received_paise", 0)
            row["received_paise"] = received.get(row["project_id"], 0) + before if ordered else None
        self.panels["by_project"] = rows

    def service_board(self) -> list[dict[str, Any]] | None:
        orders: list[dict[str, Any]] | None = _call(
            "service_orders", self.db, self.actor, **_only(self.project_id)
        )
        self.panels |= self.desk.service_board(orders)
        return orders

    def buying(self, rfqs: dict[str, Any] | None) -> None:
        """The boards and charts the management and procurement dashboards share."""
        self.panels |= self.desk.requisition_panels()
        self.panels |= self.desk.rfq_panels((rfqs or {}).get("min_quotations"))
        self.panels |= self.desk.order_panels()
        self.service_board()
        ids = None
        if self.category is not None:
            ids = {r["id"] for r in self.desk.rfqs or ()}
        found = _call("charts", self.db, self.actor, rfq_ids=ids, **_only(self.project_id))
        for row in (found or {}).get("price_distribution", ()):
            row["item_code"] = self.desk.item_code(row.pop("item_id"))
        self.add(**(found or {}))


def dashboard(
    db: Session,
    actor: Principal,
    *,
    view: str | None = None,
    project_id: uuid.UUID | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """One of the four dashboards. `view` defaults to this person's own."""
    allowed = views_for(db, actor)
    chosen = view or allowed[0]
    if chosen not in VIEWS:
        raise Conflict(f"a dashboard view is one of {list(VIEWS)}")
    if chosen not in allowed:
        raise Forbidden()
    projects = _projects(db, actor)
    if project_id is not None:
        projects = [p for p in projects if str(p["id"]) == str(project_id)]
        if not projects:
            raise NotAvailable()
    asked = _Asked(db, actor, projects, project_id, category)
    builder = {
        MANAGEMENT: _management,
        PROCUREMENT: _procurement,
        ENGINEERING: _engineering,
        FINANCE: _finance,
    }[chosen]
    absent = builder(asked)
    return {
        "view": chosen,
        "views": list(allowed),
        "method": METHOD,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "projects_in_scope": len(projects),
        "categories": asked.desk.categories,
        "not_by_category": list(NOT_BY_CATEGORY) if category is not None else [],
        "sources_wired": list(sources.wired()),
        "panels": asked.panels,
        "not_available": sources.absences(*absent),
    }


def _management(a: _Asked) -> tuple[str, ...]:
    a.approvals()
    money = a.money()
    if money["has_plans"]:
        a.panels["budget"] = {
            "projects": len(money["plans"]),
            "tender_value_paise": money["tender_total"],
            "approved_capex_paise": money["capex_total"],
            # The saving the plan was approved with - not a saving achieved on any award.
            "planned_saving_paise": money["planned_saving_total"],
        }
    pos, rfqs, performance = a.orders(), a.rfqs(), a.performance()
    spend, savings = a.spend(), a.savings(money, performance)
    a.add(
        rfqs=rfqs,
        purchase_orders=pos,
        spend=spend,
        savings=savings,
        vendor_performance=_vendors_perform(performance),
        procurement_plan=a.plan(),
        past_purchases=a.of_company("past_purchases") or None,
        invoices=_invoices(a.invoices(), len(a.projects)),
        payables=_payables(a.db, a.actor, a.project_id),
        stock=a.stock(),
    )
    a.by_project(money, pos, spend, savings)
    a.buying(rfqs)
    return a.absent(
        "actual_spend",
        "savings_achieved",
        "pending_approvals",
        "overdue_to_procure",
        "cycle_time",
        "vendor_performance",
        "price_distribution",
        "purchase_history",
    )


def _procurement(a: _Asked) -> tuple[str, ...]:
    a.approvals()
    money = a.money()
    rfqs = a.rfqs()
    negotiated = {r["id"] for r in a.desk.rfqs or ()} if a.narrowed else None
    a.add(
        requisitions_awaiting_rfq=a.awaiting_rfq(),
        rfqs=rfqs,
        purchase_orders=a.orders(),
        requisitions=_requisition_summary(a.db, a.actor, a.project_id),
        negotiations=_negotiations(a.db, a.actor, negotiated),
        savings=a.savings(money, a.saved()),
        procurement_plan=a.plan(),
    )
    a.buying(rfqs)
    return a.absent(
        "negotiations",
        "pending_approvals",
        "savings_achieved",
        "overdue_to_procure",
        "price_distribution",
        "cycle_time",
        "vendor_performance",
    )


def _engineering(a: _Asked) -> tuple[str, ...]:
    a.approvals()
    pos = a.orders()
    a.add(
        requisitions=_requisition_summary(a.db, a.actor, a.project_id),
        requisitions_awaiting_rfq=a.awaiting_rfq(),
        stock=a.stock(),
        procurement_plan=a.plan(),
    )
    if pos is not None:
        a.panels["deliveries"] = {
            "live": pos.get("live"),
            "overdue": pos.get("overdue"),
            "due_soon": pos.get("due_soon"),
            "due_within_days": pos.get("due_within_days"),
        }
    a.by_project(a.money(), pos, None, None)
    a.panels |= a.desk.requisition_panels()
    a.panels |= a.desk.order_panels()
    a.service_board()
    return a.absent("pending_approvals", "stock_on_hand", "overdue_to_procure")


def _finance(a: _Asked) -> tuple[str, ...]:
    """What is committed, what vendors have invoiced, and what is waiting to be paid."""
    a.approvals()
    money = a.money()
    pos, spend = a.orders(), a.spend()
    bills = a.invoices()
    a.add(
        purchase_orders=pos,
        spend=spend,
        invoices=_invoices(bills, len(a.projects)),
        payables=_payables(a.db, a.actor, a.project_id),
        service_orders=_service_orders(a.service_board()),
    )
    a.by_project(money, pos, spend, None)
    a.panels |= a.desk.invoice_panels(bills if "invoices" in a.panels else None)
    return a.absent(
        "invoices",
        "payables",
        "pending_approvals",
        "service_order_accrual",
        "actual_spend",
    )


def _project_rows(
    db: Session,
    actor: Principal,
    projects: list[dict[str, Any]],
    money: dict[str, Any],
    pos: dict[str, Any] | None,
    spend: dict[str, Any] | None,
    savings: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """One row per project: its plan, what is committed and spent against it, how much of its own
    time has passed, and the tender conditions a person has rated high."""
    today = dt.date.today()
    risk = _risk(db, projects)
    late = (pos or {}).get("late_by_project", {})
    rows = []
    for project in projects:
        pid = str(project["id"])
        plan = money["plans"].get(pid)
        committed = money["committed"].get(pid)
        spent = (spend or {}).get("by_project", {}).get(pid)
        committed_paise = int(committed["committed_paise"]) if committed else 0
        capex = int(plan["capex_budget_paise"]) if plan else 0
        rows.append(
            {
                "project_id": pid,
                "code": project.get("code"),
                "name": project.get("name"),
                "business_model": project.get("business_model"),
                "status": project.get("status"),
                "tender_value_paise": int(plan["tender_value_paise"]) if plan else None,
                "approved_capex_paise": capex or None,
                "planned_saving_paise": int(plan["planned_saving_paise"]) if plan else None,
                "committed_paise": committed_paise if committed else None,
                "orders": int(committed["orders"]) if committed else None,
                "capex_used_bp": _share_bp(committed_paise, capex) if plan and committed else None,
                "invoiced_paise": spent["invoiced_paise"] if spent else None,
                "paid_paise": spent["paid_paise"] if spent else None,
                "achieved_saving_paise": (savings or {}).get("by_project", {}).get(project["code"]),
                "elapsed_bp": _elapsed_bp(project, today),
                "duration_months": project.get("duration_months"),
                "late_orders": int(late.get(pid, 0)) if pos and "late_by_project" in pos else None,
                "tender_conditions": risk.get(pid),
            }
        )
    return rows


# -- the start page ---------------------------------------------------------------------


def start(db: Session, actor: Principal, *, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """The way from a requisition to a paid bill: what is open at each step, and what waits
    for this person. A step this person may not open is left out."""
    projects = _projects(db, actor)
    if project_id is not None:
        projects = [p for p in projects if str(p["id"]) == str(project_id)]
        if not projects:
            raise NotAvailable()
    asked = _Asked(db, actor, projects, project_id, None)
    desk, steps = asked.desk, {}

    def step(name: str, count: int, waiting: int = 0) -> None:
        steps[name] = {"open": count, "waiting": waiting}

    approvals = _approvals(db, actor, project_id) or {"by_ladder": {}}
    # A Super Admin may decide in anybody's place, so for them every open one waits.
    admin = SUPER_ADMIN in user_roles(db, actor.user_id)
    turn = "open" if admin else "waiting_for_me"
    mine = {k: int(v.get(turn, 0)) for k, v in approvals["by_ladder"].items()}
    panels = desk.requisition_panels()
    if panels:
        step("requisitions", panels["open_requisitions"]["count"], mine.get("requisition", 0))
    board = desk.rfq_panels((asked.rfqs() or {}).get("min_quotations"))
    if board:
        buys = actor.permissions.intersection({"rfq.create", "quotations.award"})
        counts = board["rfq_board"]
        step(
            "rfq",
            counts["material_open"] + counts["service_open"],
            counts["material_waiting"] if buys else 0,
        )
        ready = board["to_compare"]["count"]
        step("comparison", ready, ready if buys else 0)
    order = approvals["by_ladder"].get("order", {})
    step("approvals", int(order.get("open", 0)), mine.get("order", 0))
    bills = _invoices(asked.invoices(), len(asked.projects))
    if desk.order_panels():
        placed = asked.orders() or {}
        wanting = int(placed.get("awaiting_acknowledgement", 0))
        if bills is not None:
            wanting += bills["to_verify"]["count"] + bills["failed_match"]["count"]
        step("orders", int(placed.get("live", 0)), wanting)
    if bills is not None:
        step("payables", sum(box["count"] for box in bills.values()))
    return {"method": METHOD, "steps": steps}


# -- the CEO summary --------------------------------------------------------------------


def ceo_summary(
    db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """One page for the whole company, or for one project of it. Read-only, and deliberately
    plain: it carries the figures and the counts, and it names what it cannot carry."""
    projects = _projects(db, actor)
    if project_id is not None:
        projects = [p for p in projects if str(p["id"]) == str(project_id)]
        if not projects:
            raise NotAvailable()
    asked = _Asked(db, actor, projects, project_id, None)
    desk = asked.desk
    money = _money(db, actor, projects, project_id)
    pos = asked.orders()
    rfqs = asked.rfqs()
    requisitions = _requisition_summary(db, actor, project_id)
    vendors = _vendor_counts(db, actor)
    approvals = _approvals(db, actor, project_id)
    risk = _risk(db, projects)
    performance = asked.performance()
    spend, savings = asked.spend(), asked.savings(money, performance)
    bills, planned = asked.invoices(), _call("plan", db, actor, **_only(project_id))
    overdue = [i for p in planned or () for i in p["overdue"]]
    figures: dict[str, Any] = {}
    served = _served(
        _add(
            figures,
            spend=spend,
            savings=savings,
            invoices=_invoices(bills, len(projects)),
            payables=_payables(db, actor, project_id),
            stock=asked.stock(),
            negotiations=_negotiations(
                db, actor, {r["id"] for r in desk.rfqs or ()} if project_id is not None else None
            ),
            vendor_performance=_vendors_perform(performance),
            procurement_plan=_plan_of(planned),
        )
    )

    headline: dict[str, Any] = {"projects": len(projects)}
    if money["has_plans"]:
        headline["approved_capex_paise"] = money["capex_total"]
        headline["tender_value_paise"] = money["tender_total"]
        headline["planned_saving_paise"] = money["planned_saving_total"]
    if money["has_committed"]:
        headline["committed_paise"] = money["committed_total"]
        headline["committed_share_of_capex_bp"] = _share_bp(
            money["committed_total"] or 0, money["capex_total"]
        )
    if spend is not None:
        headline["invoiced_paise"] = spend["invoiced_paise"]
        headline["paid_paise"] = spend["paid_paise"]
    if savings is not None:
        headline["achieved_saving_paise"] = savings["achieved_paise"]
    if "payables" in figures:
        headline["bills_overdue"] = figures["payables"]["overdue_bills"]
        headline["bills_overdue_paise"] = figures["payables"]["overdue_paise"]
    if "stock" in figures:
        headline["stock_value_paise"] = figures["stock"]["stock_value_paise"]
        headline["stock_low_or_finished"] = figures["stock"]["low_or_out_of_stock"]
    if "vendor_performance" in figures:
        headline["vendor_on_time_pct"] = figures["vendor_performance"]["on_time_pct"]
    if "procurement_plan" in figures:
        headline["overdue_to_procure"] = figures["procurement_plan"]["overdue_to_procure"]
        headline["ld_exposure_paise"] = figures["procurement_plan"]["ld_exposure_paise"]
    if pos is not None:
        headline["live_orders"] = pos.get("live")
        headline["orders_overdue"] = pos.get("overdue")
    placed = desk.order_panels()
    if placed:
        # With those placed before this system was used, as the committed value has them.
        before = sum(int(o["orders"]) for p, o in money["openings"].items() if p in desk.codes)
        headline["orders_total"] = placed["orders_total"] + before
        headline["orders_awaiting_delivery"] = placed["to_receive"]["count"]
    if rfqs is not None:
        headline["open_rfqs"] = rfqs["open"]
    if approvals is not None:
        headline["approvals_open"] = approvals["open"]
        headline["approvals_open_value_paise"] = approvals["open_value_paise"]
        # The purchases in the chain, as the Dashboard's box has them; the two above also
        # count requisitions.
        chain = approvals["by_ladder"].get("order", {})
        headline["order_approvals"] = {
            "open": int(chain.get("open", 0)),
            "open_value_paise": int(chain.get("open_value_paise", 0)),
            "waiting_on": chain.get("waiting_on", {}),
        }
        if "waiting_for_me" in approvals:
            headline["approvals_waiting_for_me"] = approvals["waiting_for_me"]
    if vendors is not None:
        headline["vendors_registered"] = vendors["registered"]
        headline["vendors_approved"] = vendors["approved"]
    late_items = Counter(i["project_id"] for i in overdue)
    departments = _department_rows(db, actor, projects, requisitions)
    opened, committed = desk.open_by_department(), desk.committed_by_department()
    late_for = Counter(i["department_id"] for i in overdue)
    for row in departments:
        row["requisitions_open"] = opened[row["department_id"]]
        row["committed_paise"] = (
            None if committed is None else committed.get(row["department_id"], 0)
        )
        row["overdue_to_procure"] = None if planned is None else late_for[row["department_id"]]
    high_risk = sum(int(r.get("high", 0)) for r in risk.values())
    pending_conditions = sum(int(r.get("pending", 0)) for r in risk.values())
    if risk:
        headline["tender_conditions_high_risk"] = high_risk
        headline["tender_conditions_awaiting_decision"] = pending_conditions

    exposure = {c["project_id"]: c["ld_exposure_paise"] for c in planned or ()}
    rows = [
        row
        | _health(row, None if planned is None else late_items[row["project_id"]])
        | {"ld_exposure_paise": exposure.get(row["project_id"])}
        for row in _project_rows(db, actor, projects, money, pos, spend, savings)
    ]
    return {
        "method": METHOD,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "headline": headline,
        "executive": _executive_lines(headline),
        "summary": _summary_lines(headline, requisitions),
        "figures": figures,
        "attention": desk.attention(
            overdue, bills, names={d["department_id"]: d["name"] for d in departments}
        ),
        "also_attention": _also_attention(rows, headline),
        "projects": rows,
        "departments": departments,
        "not_available": sources.absences(
            *_without(
                (
                    "actual_spend",
                    "savings_achieved",
                    "overdue_to_procure",
                    "pending_approvals",
                    *(("committed_by_department",) if committed is None else ()),
                    *(("project_health",) if planned is None else ()),
                    "invoices",
                    "payables",
                    "stock_on_hand",
                    "negotiations",
                    "vendor_performance",
                ),
                *served,
                *(("pending_approvals",) if approvals is not None else ()),
            )
        ),
    }


MAX_ATTENTION = 12


def _also_attention(rows: list[dict[str, Any]], headline: dict[str, Any]) -> list[dict[str, Any]]:
    """What `Desk.attention` does not list record by record, the serious first: read off the
    figures, never rated by opinion. "High" is money or time already lost or over a
    limit a person set; the rest may still be put right in time."""
    out: list[dict[str, Any]] = []

    def say(high: bool, text: str, page: str, project: str | None = None) -> None:
        severity = "high" if high else "medium"
        out.append({"severity": severity, "text": text, "page": page, "project_id": project})

    for r in rows:
        name, pid = f"{r['code']}: ", r["project_id"]
        capex, committed = r["approved_capex_paise"], r["committed_paise"]
        if capex and committed is not None and committed > capex:
            over = _rupees(committed - capex)
            say(True, f"{name}orders are {over} over the approved CAPEX.", "budget", pid)
        if r["ld_exposure_paise"]:
            risk = _rupees(int(r["ld_exposure_paise"]))
            say(True, f"{name}late buying puts {risk} of penalty at risk.", "planner", pid)
        if (r["tender_conditions"] or {}).get("high"):
            high = _many(int(r["tender_conditions"]["high"]), "tender condition")
            say(True, f"{name}{high} marked high risk.", "tender", pid)
    if headline.get("bills_overdue"):
        due = _rupees(int(headline["bills_overdue_paise"]))
        say(True, f"{_many(headline['bills_overdue'], 'bill')} overdue, {due}.", "payables")
    if headline.get("stock_low_or_finished"):
        low = _many(headline["stock_low_or_finished"], "stock line")
        say(False, f"{low} low or finished.", "inventory")
    return sorted(out, key=lambda x: x["severity"] != "high")[:MAX_ATTENTION]


def _health(row: dict[str, Any], overdue: int | None) -> dict[str, Any]:
    """Red: three planned materials past their RFQ date, or any late order. Watch: one or two
    such materials. Not judged when the plan cannot be read."""
    late = row["late_orders"] or 0
    if overdue is None:
        return {"overdue_to_procure": None, "health": None}
    health = "red" if overdue >= 3 or late else "watch" if overdue else "on_track"
    return {"overdue_to_procure": overdue, "health": health}


def _short(paise: int) -> str:
    """Crores, lakhs or whole rupees, as the boxes on the page write them."""
    rupees = paise / 100
    for size, name in ((10_000_000, "Cr"), (100_000, "L")):
        if abs(rupees) >= size:
            return f"\u20b9{rupees / size:.2f} {name}"
    return f"\u20b9{rupees:,.0f}"


def _many(count: int, one: str) -> str:
    return f"{count} {one}{'' if count == 1 else 's'}"


def _executive_lines(headline: dict[str, Any]) -> list[dict[str, str]]:
    """The reference's four sentences: money, what is late to buy, approvals, tender risk.
    Each is read off the headline, and is left out when its figure is missing."""
    out: list[str] = []
    capex, committed = headline.get("approved_capex_paise"), headline.get("committed_paise")
    if capex:
        text = f"{_many(headline['projects'], 'project')} with approved CAPEX of {_short(capex)}"
        if committed is not None:
            text += f"; {_short(committed)} ({round(committed * 100 / capex)}%) is committed"
        if "achieved_saving_paise" in headline:
            text += (
                f" and savings against tender stand at {_short(headline['achieved_saving_paise'])}"
            )
        out.append(text + ".")
    late, exposure = headline.get("overdue_to_procure"), headline.get("ld_exposure_paise")
    if late:
        text = f"{_many(late, 'item')} {'has' if late == 1 else 'have'} passed the RFQ-by date"
        text += " without a requisition"
        if exposure:
            text += (
                f" \u2013 up to {_short(exposure)} of liquidated-damage exposure if not raised now"
            )
        out.append(text + ".")
    elif late == 0:
        out.append("Procurement is on schedule \u2013 no item has passed its RFQ-by date.")
    chain = headline.get("order_approvals")
    waiting = chain["open"] if chain else None
    if chain and waiting:
        text = f"{_many(waiting, 'approval')} worth {_short(chain['open_value_paise'])}"
        text += f" {'is' if waiting == 1 else 'are'} in the chain"
        turns = chain["waiting_on"]
        if turns:
            longest = max(turns, key=lambda role: turns[role])
            text += f"; the longest queue is at {longest.replace('_', ' ').title()}"
        out.append(text + ".")
    elif waiting == 0:
        out.append("No approvals are waiting.")
    high = headline.get("tender_conditions_high_risk")
    if high:
        out.append(f"{_many(high, 'high-risk tender condition')} being tracked.")
    elif high == 0:
        out.append("No high-risk tender conditions flagged.")
    return [{"text": line, "method": METHOD} for line in out]


def _summary_lines(
    headline: dict[str, Any], requisitions: dict[str, Any] | None
) -> list[dict[str, str]]:
    """The reference shows this card as "AI summary (simulated)". There is nothing AI about
    it: every sentence is read straight off the figures above, so it is labelled
    `deterministic` and no provider is involved. A sentence whose figure is missing is not
    written at all - a summary that says "0% committed" when nothing publishes committed
    value would be a false statement about the company, not a blank panel.
    """
    lines: list[dict[str, str]] = []
    projects = int(headline.get("projects", 0))
    capex = headline.get("approved_capex_paise")
    if projects and capex is not None:
        sentence = f"{projects} project{'s' if projects != 1 else ''} with approved CAPEX of"
        sentence += f" {_rupees(int(capex))}"
        committed = headline.get("committed_paise")
        share = headline.get("committed_share_of_capex_bp")
        if committed is not None and share is not None:
            sentence += (
                f"; {_rupees(int(committed))} ({share / 100:.0f}%) is committed through"
                " purchase orders."
            )
        else:
            sentence += "."
        lines.append({"text": sentence, "method": METHOD})
    planned = headline.get("planned_saving_paise")
    achieved = headline.get("achieved_saving_paise")
    if planned is not None:
        text = f"The approved plans carry a planned saving of {_rupees(int(planned))}"
        text += " against tender value."
        if achieved is None:
            text += " What has actually been saved cannot be shown here."
        lines.append({"text": text, "method": METHOD})
    if achieved is not None:
        saved = "saved" if achieved >= 0 else "cost more by"
        text = f"Orders placed so far have {saved} {_rupees(abs(int(achieved)))} against tender"
        lines.append({"text": f"{text} rates.", "method": METHOD})
    invoiced = headline.get("invoiced_paise")
    if invoiced is not None:
        text = f"Vendors' accepted invoices come to {_rupees(int(invoiced))}, of which"
        text += f" {_rupees(int(headline['paid_paise']))} is paid."
        lines.append({"text": text, "method": METHOD})
    late_bills = headline.get("bills_overdue")
    if late_bills:
        text = f"{late_bills} bill{'s are' if late_bills != 1 else ' is'} overdue, worth"
        text += f" {_rupees(int(headline['bills_overdue_paise']))}."
        lines.append({"text": text, "method": METHOD})
    if requisitions is not None and requisitions["raised"]:
        lines.append(
            {
                "text": (
                    f"{requisitions['raised']} requisitions have been raised,"
                    f" {requisitions['awaiting_approval']} are waiting for approval and"
                    f" {requisitions['approved']} are approved."
                ),
                "method": METHOD,
            }
        )
    overdue = headline.get("orders_overdue")
    if overdue is not None:
        lines.append(
            {
                "text": (
                    f"{overdue} purchase order{'s are' if overdue != 1 else ' is'} past the"
                    " delivery date."
                    if overdue
                    else "No purchase order is past its delivery date."
                ),
                "method": METHOD,
            }
        )
    open_approvals = headline.get("approvals_open")
    if open_approvals is not None:
        value = headline.get("approvals_open_value_paise")
        if open_approvals:
            sentence = (
                f"{open_approvals} request{'s' if open_approvals != 1 else ''} are waiting"
                " for a decision"
            )
            if value:
                sentence += f", worth {_rupees(int(value))}"
            sentence += "."
        else:
            sentence = "Nothing is waiting for a decision."
        lines.append({"text": sentence, "method": METHOD})
    high = headline.get("tender_conditions_high_risk")
    if high is not None:
        waiting = int(headline.get("tender_conditions_awaiting_decision", 0))
        text = (
            f"{high} tender condition{'s' if high != 1 else ''} have been rated high risk"
            if high
            else "No tender condition has been rated high risk"
        )
        if waiting:
            text += f", and {waiting} extracted condition{'s' if waiting != 1 else ''} still"
            text += " await a reviewer's decision"
        lines.append({"text": text + ".", "method": METHOD})
    return lines


def _department_rows(
    db: Session,
    actor: Principal,
    projects: list[dict[str, Any]],
    requisitions: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """The department scorecard: what each department was allocated and what it has
    raised. What a department has **committed** is absent - an order carries no department."""
    departments = sources.reader("departments")
    if departments is None:
        return []
    raised: dict[str, dict[str, Any]] = {}
    for row in (requisitions or {}).get("departments", ()):
        if row.get("department_id"):
            raised[str(row["department_id"])] = row
    plans = {str(p["project_id"]): p for p in (_call("capex_plans", db) or ())}
    rows = []
    for project in projects:
        pid = str(project["id"])
        plan = plans.get(pid)
        capex = int(plan["capex_budget_paise"]) if plan else None
        for dept in departments(db, uuid.UUID(pid)):
            share_bp = int(getattr(dept, "capex_share_bp", 0) or 0)
            mine = raised.get(str(getattr(dept, "id", "")), {})
            rows.append(
                {
                    "project_id": pid,
                    "project_code": project.get("code"),
                    "department_id": str(getattr(dept, "id", "")),
                    "name": getattr(dept, "name", None),
                    "capex_share_bp": share_bp,
                    "allocation_paise": (
                        None if capex is None else round(capex * share_bp / FULL_SHARE_BP)
                    ),
                    "requisitions_raised": int(mine["raised"]) if mine else 0,
                    "requisitions_awaiting_approval": (
                        int(mine["awaiting_approval"]) if mine else 0
                    ),
                }
            )
    return rows


def _rupees(paise: int) -> str:
    """Whole rupees with Indian digit grouping, for a sentence a person reads."""
    rupees = paise // 100
    text = str(abs(rupees))
    if len(text) > 3:
        head, tail = text[:-3], text[-3:]
        parts: list[str] = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        text = ",".join([*parts, tail])
    return ("-" if rupees < 0 else "") + "Rs " + text
