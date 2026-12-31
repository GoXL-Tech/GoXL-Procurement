"""The Dashboard's lists, boards and filters: the records behind its count boxes.

Everything is read through the registered readers (`sources`), and every list needs the
permission of the screen it comes from. A list whose module or permission is not there is
left out. The rules for a requisition's stage are those of the Analytics & Reports funnel.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from functools import cached_property
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

Rows = list[dict[str, Any]]
Ask = Callable[..., Any]

ROWS = 6  # what one list shows; its own screen has the rest
BOARD_ROWS = 40
NEEDED_SOON_DAYS = 15
ARRIVING_SOON_DAYS = 10
LIVE_ORDER = ("issued", "acknowledged", "closed")
OPEN_ORDER = ("issued", "acknowledged")
LIVE_RFQ = ("draft", "pending_release", "open")
SERVICES = "Services"
OTHER = "Other"
STAGES = (
    "submitted",
    "rfq_issued",
    "quotes_received",
    "negotiation",
    "pending_approval",
    "po_issued",
    "delivered",
)
BEFORE_ORDER = STAGES[:5]


def _date(value: Any) -> dt.date:
    return dt.date.fromisoformat(str(value)[:10])


class Desk:
    """One person's records for one request, narrowed to a project and a category."""

    def __init__(
        self,
        db: Session,
        actor: Principal,
        ask: Ask,
        *,
        codes: dict[str, str],
        project_id: str | None = None,
        category: str | None = None,
    ) -> None:
        self.db, self.actor, self.ask = db, actor, ask
        self.codes, self.project_id, self.category = codes, project_id, category
        self.today = dt.date.today()

    # -- reading ----------------------------------------------------------------------

    def _in_project(self, rows: Any) -> Rows:
        """The owning module already kept to the projects this person may see."""
        only = self.project_id
        return [r for r in rows if only is None or str(r["project_id"]) == only]

    @cached_property
    def _all_requisitions(self) -> Rows | None:
        rows = self.ask("requisition_list", self.db, self.actor)
        return None if rows is None else self._in_project(rows)

    @cached_property
    def _category_of_requisition(self) -> dict[str, str]:
        names = self.ask("item_categories", self.db) or {}
        return {
            r["id"]: SERVICES if r["kind"] == "service" else names.get(r["item_id"] or "", OTHER)
            for r in self._all_requisitions or ()
        }

    @cached_property
    def _category_of_rfq(self) -> dict[str, str]:
        known = self._category_of_requisition
        return {r["id"]: known.get(r["requisition_id"] or "", OTHER) for r in self._all_rfqs or ()}

    @cached_property
    def _openable_rfqs(self) -> Rows | None:
        rows = self.ask("rfq_list", self.db, self.actor)
        return None if rows is None else self._in_project(rows)

    @cached_property
    def _all_rfqs(self) -> Rows | None:
        """For counts and stages: also when this person may not open the RFQ screen."""
        if self._openable_rfqs is not None:
            return self._openable_rfqs
        rows = self.ask("rfqs", self.db, self.actor)
        return None if rows is None else self._in_project(rows)

    @cached_property
    def categories(self) -> list[str]:
        """What the category filter offers: only what somebody has asked for."""
        return sorted(set(self._category_of_requisition.values()))

    @cached_property
    def requisitions(self) -> Rows | None:
        rows, known = self._all_requisitions, self._category_of_requisition
        if rows is None or self.category is None:
            return rows
        return [r for r in rows if known[r["id"]] == self.category]

    @cached_property
    def rfqs(self) -> Rows | None:
        rows, known = self._all_rfqs, self._category_of_rfq
        if rows is None or self.category is None:
            return rows
        return [r for r in rows if known[r["id"]] == self.category]

    def of_category(self, rows: Any) -> Rows:
        """Purchase orders, through the RFQ each came from."""
        kept = self._in_project(rows)
        if self.category is None:
            return kept
        known = self._category_of_rfq
        return [r for r in kept if known.get(r["rfq_id"] or "", OTHER) == self.category]

    @cached_property
    def _openable_orders(self) -> Rows | None:
        rows = self.ask("order_list", self.db, self.actor)
        return None if rows is None else self.of_category(rows)

    @cached_property
    def orders(self) -> Rows | None:
        """For counts and stages: also when this person may not open the order screen."""
        if self._openable_orders is not None:
            return self._openable_orders
        rows = self.ask("po_listing", self.db, self.actor)
        return None if rows is None else self.of_category(rows)

    @cached_property
    def quotes(self) -> Counter[str]:
        ids = [uuid.UUID(r["id"]) for r in self.rfqs or ()]
        found = self.ask("quoted_vendors", self.db, ids) if ids else ()
        return Counter(str(rfq) for rfq, _vendor in found or ())

    @cached_property
    def awarded(self) -> dict[str, str]:
        """RFQs whose award waits for approval or is approved: no longer collecting."""
        ids = [uuid.UUID(r["id"]) for r in self.rfqs or ()]
        return dict(self.ask("award_statuses", self.db, ids) or {}) if ids else {}

    @cached_property
    def collecting(self) -> Rows:
        return [r for r in self.rfqs or () if r["status"] == "open" and r["id"] not in self.awarded]

    @cached_property
    def vendor_names(self) -> dict[str, str]:
        refs = self.ask("vendors", self.db, self.actor.org_id) or {}
        return {str(k): v.name for k, v in refs.items()}

    def invited(self, rfq_id: str) -> int:
        return len(self.ask("rfq_vendors", self.db, uuid.UUID(rfq_id)) or ())

    # -- where each requisition is -----------------------------------------------------

    @cached_property
    def _order_of_rfq(self) -> dict[str, dict[str, Any]]:
        return {
            o["rfq_id"]: o for o in self.orders or () if o["rfq_id"] and o["status"] in LIVE_ORDER
        }

    @cached_property
    def _rfq_of_requisition(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rfq in sorted(self.rfqs or (), key=lambda r: str(r["created_at"])):
            if rfq["requisition_id"] and rfq["status"] != "cancelled":
                out[rfq["requisition_id"]] = rfq
        return out

    def rfq_stage(self, rfq: dict[str, Any]) -> str:
        award = self.awarded.get(rfq["id"])
        if rfq["id"] in self._order_of_rfq or award == "approved":
            return "order_released"  # an award for work becomes a service order
        if award is not None:
            return "final_approval"
        if rfq["in_negotiation"]:
            return "negotiation"
        if rfq["status"] in ("draft", "pending_release"):
            return "awaiting_release"
        if rfq["status"] == "open":
            return "collecting_quotes"
        return "compare" if self.quotes[rfq["id"]] and rfq["status"] == "closed" else rfq["status"]

    @cached_property
    def stages(self) -> dict[str, str]:
        out = {}
        for r in self.requisitions or ():
            if r["status"] in ("draft", "rejected", "withdrawn"):
                continue
            rfq = self._rfq_of_requisition.get(r["id"])
            if rfq is None:
                out[r["id"]] = "submitted"
                continue
            stage = self.rfq_stage(rfq)
            if stage == "order_released":
                got = self._order_of_rfq.get(rfq["id"], {}).get("received")
                full = got is not None and got["status"] == "full"
                out[r["id"]] = "delivered" if full else "po_issued"
            elif stage == "final_approval":
                out[r["id"]] = "pending_approval"
            elif stage == "negotiation":
                out[r["id"]] = "negotiation"
            else:
                out[r["id"]] = "quotes_received" if self.quotes[rfq["id"]] else "rfq_issued"
        return out

    # -- the panels ---------------------------------------------------------------------

    def _requisition(self, r: dict[str, Any]) -> dict[str, Any]:
        due = _date(r["required_by"])
        return {
            "id": r["id"],
            "number": r["number"],
            "description": r["description"],
            "priority": r["priority"],
            "required_by": r["required_by"],
            "days_left": (due - self.today).days,
            "stage": self.stages.get(r["id"]),
        }

    def requisition_panels(self) -> dict[str, Any]:
        if self.requisitions is None:
            return {}
        rows = sorted(self.requisitions, key=lambda r: str(r["required_by"]))
        opened = [r for r in rows if self.stages.get(r["id"], "delivered") != "delivered"]
        waiting = self.waiting_for_rfq
        soon = [
            r
            for r in opened
            if self.stages[r["id"]] in BEFORE_ORDER
            and (_date(r["required_by"]) - self.today).days <= NEEDED_SOON_DAYS
        ]
        counted = Counter(self.stages.values())
        out: dict[str, Any] = {
            "open_requisitions": {
                "count": len(opened),
                "critical": sum(1 for r in opened if r["priority"] == "critical"),
                "delivered": counted["delivered"],
                "rows": [self._requisition(r) for r in opened[:ROWS]],
            },
            "needed_soon": {
                "count": len(soon),
                "within_days": NEEDED_SOON_DAYS,
                "rows": [self._requisition(r) for r in soon[:3]],
            },
            "requisition_stages": [{"stage": s, "count": counted[s]} for s in STAGES],
        }
        if waiting is not None:
            out["to_send"] = {
                "count": len(waiting),
                "critical": sum(1 for r in waiting if r["priority"] == "critical"),
                "rows": [self._requisition(r) for r in waiting[:ROWS]],
            }
        return out

    @cached_property
    def waiting_for_rfq(self) -> Rows | None:
        """The "Requisition queue" of RFQ Management, narrowed."""
        found = self.ask("awaiting_rfq", self.db, self.actor)
        if found is None or self.requisitions is None:
            return None
        mine = {r["id"] for r in self.requisitions}
        return sorted((r for r in found if r["id"] in mine), key=lambda r: str(r["required_by"]))

    def rfq_panels(self, minimum: int | None) -> dict[str, Any]:
        if self._openable_rfqs is None or self.rfqs is None:
            return {}
        service = {r["id"] for r in self._all_requisitions or () if r["kind"] == "service"}
        asked = {r["id"]: r["number"] for r in self._all_requisitions or ()}

        def kind(rfq: dict[str, Any]) -> str:
            return "service" if rfq["requisition_id"] in service else "material"

        opened = self.collecting
        invited = {r["id"]: self.invited(r["id"]) for r in opened}
        shown = self.rfqs[:BOARD_ROWS]
        invited |= {r["id"]: self.invited(r["id"]) for r in shown if r["id"] not in invited}
        ready = [
            r
            for r in opened
            if minimum and self.quotes[r["id"]] >= minimum and not r["in_negotiation"]
        ]
        waiting = Counter("service" if r["id"] in service else "material" for r in self.queue_rows)
        kinds = Counter(kind(r) for r in self.rfqs)
        collecting = Counter(kind(r) for r in opened)
        stages = {r["id"]: self.rfq_stage(r) for r in self.rfqs}
        return {
            "rfq_board": {
                "material_open": collecting["material"],
                "service_open": collecting["service"],
                "material_waiting": waiting["material"],
                "service_waiting": waiting["service"],
                "quotes_awaited": sum(
                    max(0, invited[r["id"]] - self.quotes[r["id"]]) for r in opened
                ),
                "final_approval": sum(1 for s in stages.values() if s == "final_approval"),
                "total": len(self.rfqs),
                "material_total": kinds["material"],
                "service_total": kinds["service"],
                "rows": [
                    {
                        "id": r["id"],
                        "number": r["number"],
                        "project": self.codes.get(r["project_id"]),
                        "requisition": asked.get(r["requisition_id"] or ""),
                        "kind": kind(r),
                        "description": r["description"],
                        "quoted": self.quotes[r["id"]],
                        "invited": invited[r["id"]],
                        "deadline": r["quotation_deadline"],
                        "stage": stages[r["id"]],
                    }
                    for r in shown
                ],
            },
            "to_compare": {
                "count": len(ready),
                "rows": [
                    {
                        "id": r["id"],
                        "number": r["number"],
                        "description": r["description"],
                        "quoted": self.quotes[r["id"]],
                        "invited": invited[r["id"]],
                    }
                    for r in ready[:ROWS]
                ],
            },
        }

    @property
    def queue_rows(self) -> Rows:
        return self.waiting_for_rfq or []

    def order_panels(self) -> dict[str, Any]:
        if self._openable_orders is None or self.orders is None:
            return {}
        live = [o for o in self.orders if o["status"] in OPEN_ORDER]
        # An order that has fully arrived waits for its bill, not for a delivery.
        coming = [o for o in live if o["received"] is None or o["received"]["status"] != "full"]
        coming.sort(key=lambda o: str(o["delivery_due"]))
        late = [o for o in coming if _date(o["delivery_due"]) < self.today]
        soon = self.today + dt.timedelta(days=ARRIVING_SOON_DAYS)
        return {
            "orders_total": sum(1 for o in self.orders if o["status"] in LIVE_ORDER),
            "to_receive": {
                "count": len(coming),
                "due_soon": sum(1 for o in coming if _date(o["delivery_due"]) <= soon),
                "within_days": ARRIVING_SOON_DAYS,
                "rows": [self._delivery(o) for o in coming[:ROWS]],
            },
            "late_orders": {
                "count": len(late),
                "rows": [self._delivery(o) for o in late[:ROWS]],
            },
        }

    def _lines(self, order: dict[str, Any]) -> Rows:
        return list(self.ask("order_lines", self.db, uuid.UUID(order["id"])) or ())

    def _delivery(self, order: dict[str, Any]) -> dict[str, Any]:
        got = (order["received"] or {}).get("by_line", {})
        lines = self._lines(order)
        return {
            "id": order["id"],
            "number": order["number"],
            "vendor": self.vendor_names.get(order["vendor_org_id"]),
            "due": order["delivery_due"],
            "days_late": max(0, (self.today - _date(order["delivery_due"])).days),
            # Per line: one order can carry bags and kilograms, which do not add up.
            "pending": [
                {"quantity": str(left), "uom": line["uom"]}
                for line in lines
                if (left := Decimal(line["quantity"]) - Decimal(got.get(line["line_ref"], "0"))) > 0
            ],
        }

    def received_value(self) -> dict[str, int]:
        """What has been accepted at site, at the order's own rate, per project."""
        out: dict[str, int] = {}
        for order in self.orders or ():
            got = (order["received"] or {}).get("by_line", {})
            if order["status"] not in LIVE_ORDER or not any(Decimal(q) for q in got.values()):
                continue
            value = sum(
                (
                    Decimal(got.get(line["line_ref"], "0")) * int(line["basic_rate_paise"])
                    for line in self._lines(order)
                ),
                Decimal(0),
            )
            out[order["project_id"]] = out.get(order["project_id"], 0) + round(value)
        return out

    def invoices_of_category(self, invoices: Rows | None) -> Rows | None:
        """An invoice is of its purchase order's category."""
        if invoices is None or self.category is None:
            return invoices
        numbers = {o["number"] for o in self.orders or ()}
        return [i for i in invoices if i["po_number"] in numbers]

    def invoice_panels(self, invoices: Rows | None) -> dict[str, Any]:
        if invoices is None:
            return {}
        unpaid = [i for i in invoices if i["status"] not in ("paid", "returned")]
        owed: dict[str, int] = {}
        for i in unpaid:
            name = i["vendor_name"] or "Vendor"
            owed[name] = owed.get(name, 0) + int(i["total_paise"])
        match = {"submitted": "not_checked", "mismatch": "mismatch"}
        return {
            "invoice_queue": {
                "count": len(unpaid),
                "rows": [
                    {
                        "id": i["id"],
                        "invoice_no": i["invoice_no"],
                        "po_number": i["po_number"],
                        "vendor": i["vendor_name"],
                        "total_paise": i["total_paise"],
                        "match": match.get(i["status"], "passed"),
                        "status": i["status"],
                    }
                    for i in unpaid[:ROWS]
                ],
            },
            "payable_by_vendor": [
                {"vendor": name, "value_paise": value}
                for name, value in sorted(owed.items(), key=lambda kv: -kv[1])[:8]
            ],
        }

    def service_board(self, orders: Rows | None) -> dict[str, Any]:
        if orders is None:
            return {}
        placed = [
            o for o in orders if o["status"] in ("released", "acknowledged", "in_progress",
                                                 "completed", "closed")
        ]  # fmt: skip
        if not placed:
            return {}
        waiting = [o for o in placed if o["bills_waiting"] or o["accrued_paise"]]

        def total(key: str) -> int:
            return sum(int(o[key]) for o in placed)

        return {
            "service_board": {
                "orders": len(placed),
                "active": sum(1 for o in placed if o["status"] not in ("completed", "closed")),
                "value_paise": total("value_paise"),
                "billed_paise": total("billed_paise"),
                "unbilled_paise": max(0, total("value_paise") - total("billed_paise")),
                "to_certify": total("bills_to_certify"),
                "to_approve": total("bills_waiting") - total("bills_to_certify"),
                "accrued_paise": total("accrued_paise"),
                "retention_held_paise": total("retention_held_paise"),
                "rows": [
                    {
                        "id": str(o["id"]),
                        "number": o["order_no"],
                        "title": o["title"],
                        "vendor": self.vendor_names.get(str(o["vendor_org_id"])),
                        "bills_open": o["bills_waiting"] + o["bills_in_finance"],
                        "to_certify_paise": o["to_certify_paise"],
                        "accrued_paise": o["accrued_paise"],
                    }
                    for o in waiting[:5]
                ],
            }
        }
