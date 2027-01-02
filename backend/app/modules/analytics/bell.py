"""The bell in the top bar: what waits for this person now (final design, `Calc.notifications`).

Two kinds of bell, chosen by designation in one table (`SHOWS`), so that who sees what can be
changed in one place (founder, 2 Jan 2027: "this will also depend on the company what they want
each member to see"):

- a designation **in the table** has a list worked out from the records each time it is asked
  for: an approval leaves it the moment it is decided, a requisition once it has its RFQ. After
  it come the person's own unread reminders of the last week;
- **any other** designation has its saved, unread messages. One that asked for something done
  since says so ("finished") instead of still asking.

Every part goes through the reader of the module that owns the record, so a person without
that screen's permission, or a company without that module, has no such line. The list is this
company's own records only.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotAvailable
from app.core.principal import Principal
from app.modules.analytics import service
from app.platform.access.public import SUPER_ADMIN, limited_to, user_roles
from app.platform.notifications.public import inbox

TELL, APPROVALS, REQUESTS, QUOTES = "to_procure", "approvals", "requisitions", "quotes"
ACKNOWLEDGE, INVOICES, DELIVERY, REMINDERS = "acknowledge", "invoices", "delivery", "reminders"

SHOWS: dict[str, tuple[str, ...]] = {
    SUPER_ADMIN: (TELL, APPROVALS, REQUESTS, QUOTES, ACKNOWLEDGE, INVOICES, DELIVERY, REMINDERS),
    "procurement_manager": (TELL, APPROVALS, REQUESTS, QUOTES, ACKNOWLEDGE, REMINDERS),
    "procurement_officer": (TELL, APPROVALS, REQUESTS, QUOTES, ACKNOWLEDGE, REMINDERS),
    "accounts_finance": (APPROVALS, INVOICES, REMINDERS),
    "engineer_in_charge": (TELL, APPROVALS, DELIVERY, REMINDERS),
    "department_head": (TELL, APPROVALS, DELIVERY, REMINDERS),
}

MIN_QUOTES = 2
DELIVERY_DAYS = 2
REMINDER_DAYS = 7
MAX_REMINDERS = 10
MAX_MESSAGES = 50
# An approval waiting for this person is already a line; its saved message is not said again.
OWN_LINES = {"workflow"}
# What the Notification Center's own scan sends: always something still open.
SCAN = "notifications"
BUYERS = {"procurement_manager", "procurement_officer"}


def bell(db: Session, actor: Principal, *, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    roles = user_roles(db, actor.user_id)
    parts = {part for role in roles for part in SHOWS.get(role, ())}
    if not parts:
        found = inbox(db, actor, unread_only=True, limit=MAX_MESSAGES)
        # A reminder about an approval whose first message is still here is the same work twice.
        asked = {n["link_path"] for n in found["items"] if n["source_module"] in OWN_LINES}
        kept = [n for n in found["items"] if not _again(n, asked)]
        count = found["unread"] - (len(found["items"]) - len(kept))
        return {"from": "messages", "count": count, "items": [_message(n) for n in kept]}
    listed = _Bell(db, actor, roles, project_id)
    items = [item for part, lines in listed.parts() if part in parts for item in lines()]
    if REMINDERS in parts:
        items += listed.reminders({i["link_path"] for i in items})
    return {"from": "records", "count": len(items), "items": items}


def _line(kind: str, title: str, about: str, link: str) -> dict[str, Any]:
    return {"kind": kind, "title": title, "about": about, "link_path": link, "finished": False}


def _message(n: dict[str, Any]) -> dict[str, Any]:
    line = _line("message", n["title"], n["body"] or "", n["link_path"])
    return {**line, "event_type": n["event_type"], "finished": n["finished"]}


def _again(n: dict[str, Any], listed: set[str]) -> bool:
    """A reminder of an approval that the bell already shows."""
    return n["source_module"] == SCAN and n["event_type"] == "approval" and n["link_path"] in listed


class _Bell:
    def __init__(
        self, db: Session, actor: Principal, roles: set[str], project_id: uuid.UUID | None
    ) -> None:
        self.db, self.actor, self.roles, self.project_id = db, actor, roles, project_id
        projects = service._projects(db, actor)
        if project_id is not None:
            projects = [p for p in projects if str(p["id"]) == str(project_id)]
            if not projects:
                raise NotAvailable()
        self.asked = service._Asked(db, actor, projects, project_id, None)
        self.desk = self.asked.desk
        only = limited_to(db, actor, "department")
        if only is None and roles <= {"department_head"}:
            only = {
                d.id
                for p in projects
                for d in service._call("departments", db, uuid.UUID(str(p["id"]))) or ()
                if d.head_user_id == actor.user_id
            }
        # None: of every department.
        self.departments = None if only is None else {str(i) for i in only}

    def parts(self) -> list[tuple[str, Callable[[], list[dict[str, Any]]]]]:
        """In the order of the final design."""
        return [
            (TELL, self.to_procure),
            (APPROVALS, self.approvals),
            (REQUESTS, self.requisitions),
            (QUOTES, self.quotes),
            (ACKNOWLEDGE, self.acknowledge),
            (INVOICES, self.invoices),
            (DELIVERY, self.delivery),
        ]

    def to_procure(self) -> list[dict[str, Any]]:
        """Planned materials the team was told to procure and has not asked for yet."""
        plans = service._call("plan", self.db, self.actor, project_id=self.project_id) or ()
        buyer = self.roles & BUYERS and SUPER_ADMIN not in self.roles
        says = "Engineering notified" if buyer else "Time to procure"
        return [
            _line(
                TELL,
                f"{says} · {item['department'] or 'Project'}",
                item["last_nudge"]["message"],
                "/planner" if buyer else "/requisitions",
            )
            for plan in plans
            for item in plan["told"]
            if self.departments is None or item["department_id"] in self.departments
        ]

    def approvals(self) -> list[dict[str, Any]]:
        found = service._call("approvals_listed", self.db, self.actor) or ()
        return [
            _line(
                APPROVALS,
                f"Approval pending: {a['reference'] or a['ladder']}",
                " · ".join(filter(None, (a["about"], service._short(a["amount_paise"])))),
                f"/approvals/{a['id']}",
            )
            for a in found
            if self.project_id is None or str(a["project_id"]) == str(self.project_id)
        ]

    def requisitions(self) -> list[dict[str, Any]]:
        return [
            _line(
                REQUESTS,
                f"New requisition {r['number']}",
                f"{str(r['priority']).capitalize()} · {r['description']}",
                "/rfq",
            )
            for r in self.desk.waiting_for_rfq or ()
        ]

    def quotes(self) -> list[dict[str, Any]]:
        quoted = self.desk.quotes
        return [
            _line(
                QUOTES,
                f"Quotes ready to compare: {r['number']}",
                f"{quoted[r['id']]} of {self.desk.invited(r['id'])} vendors responded",
                f"/quotations/{r['id']}",
            )
            for r in reversed(self.desk.collecting)
            if quoted[r["id"]] >= MIN_QUOTES
        ]

    def acknowledge(self) -> list[dict[str, Any]]:
        names = self.desk.vendor_names
        return [
            _line(
                ACKNOWLEDGE,
                "PO awaiting acknowledgement",
                f"{o['number']} · {names.get(str(o['vendor_org_id']), 'Vendor')}",
                f"/purchase-orders/{o['id']}",
            )
            for o in self.desk.orders or ()
            if o["status"] == "issued"
        ]

    def invoices(self) -> list[dict[str, Any]]:
        says = {
            "submitted": "to verify",
            "mismatch": "to verify",
            "verified": "ready for payment",
            "approved": "ready for payment",
        }
        return [
            _line(
                INVOICES,
                f"Invoice {i['invoice_no']} {says[i['status']]}",
                f"{i['po_number']} · {i['vendor_name'] or 'Vendor'}",
                f"/invoices/{i['id']}",
            )
            for i in self.asked.invoices() or ()
            if i["status"] in says
        ]

    def delivery(self) -> list[dict[str, Any]]:
        """Dispatched, not all here, and due by the day after tomorrow or late."""
        until = (dt.date.today() + dt.timedelta(days=DELIVERY_DAYS)).isoformat()
        rows = [
            o
            for o in self.desk.orders or ()
            if o["status"] == "acknowledged"
            and o["dispatched_on"]
            and (o["received_pct"] or 0) < 100
            and o["delivery_due"] < until
        ]
        if self.departments is not None:
            mine = {
                r["id"]
                for r in self.desk.requisitions or ()
                if str(r["department_id"]) in self.departments
            }
            of_rfq = {r["id"]: r["requisition_id"] for r in self.desk.rfqs or ()}
            rows = [o for o in rows if of_rfq.get(o["rfq_id"] or "") in mine]
        return [
            _line(
                DELIVERY,
                "Delivery due / overdue",
                f"{o['number']} · expected"
                f" {dt.date.fromisoformat(o['delivery_due']).strftime('%d %b %Y')}",
                f"/purchase-orders/{o['id']}",
            )
            for o in rows
        ]

    def reminders(self, listed: set[str]) -> list[dict[str, Any]]:
        """The person's unread messages that still ask for something and are not above."""
        since = dt.datetime.now(dt.UTC) - dt.timedelta(days=REMINDER_DAYS)
        found = inbox(self.db, self.actor, unread_only=True, limit=MAX_MESSAGES)["items"]
        return [
            _message(n)
            for n in found
            if (n["source_module"] == SCAN or n["kind"] != "info")
            and not n["finished"]
            and not (n["source_module"] in OWN_LINES and n["link_path"] in listed)
            and not _again(n, listed)
            and n["source_module"] != "planner"
            and dt.datetime.fromisoformat(str(n["created_at"])) >= since
        ][:MAX_REMINDERS]
