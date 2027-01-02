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
OVERDUE_EACH = 3  # of one project, in the CEO's list
NEEDED_SOON_DAYS = 15
ARRIVING_SOON_DAYS = 10
SERVICE_PLACED = ("released", "acknowledged", "in_progress", "completed", "closed")
LIVE_ORDER = ("issued", "acknowledged", "closed")
OPEN_ORDER = ("issued", "acknowledged")
LIVE_RFQ = ("draft", "pending_release", "open")
SERVICES = "Services"
STORE = "Store & Consumables"  # asked for as a small store item, not from the catalogue
OTHER = "Other"
AWAITING_APPROVAL = "awaiting_approval"  # not yet Procurement's, so not in the stage chart
STAGES = (
    "submitted",
    "rfq_issued",
    "quotes_received",
    "negotiation",
    "pending_approval",
    "po_issued",
    "delivered",
)
BEFORE_ORDER = (AWAITING_APPROVAL, *STAGES[:5])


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
        self._invited: dict[str, int] = {}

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
    def _items(self) -> dict[str, dict[str, str | None]]:
        return self.ask("items", self.db) or {}

    def item_code(self, item_id: str | None) -> str | None:
        return self._items.get(item_id or "", {}).get("code")

    @cached_property
    def _category_of_requisition(self) -> dict[str, str]:
        return {
            r["id"]: {"service": SERVICES, "small_store": STORE}.get(r["kind"])
            or self._items.get(r["item_id"] or "", {}).get("category")
            or OTHER
            for r in self._all_requisitions or ()
        }

    @cached_property
    def _called_off(self) -> dict[str, str]:
        """Requisitions answered from a bulk order -> the purchase order, "" until issued."""
        ids = [uuid.UUID(r["id"]) for r in self._all_requisitions or ()]
        found = self.ask("called_off", self.db, ids) if ids else None
        return {str(req): str(po or "") for req, po in (found or {}).items()}

    @cached_property
    def _category_of_rfq(self) -> dict[str, str]:
        known = self._category_of_requisition
        return {r["id"]: known.get(r["requisition_id"] or "", OTHER) for r in self._all_rfqs or ()}

    @cached_property
    def _openable_rfqs(self) -> Rows | None:
        rows = self.ask("rfq_list", self.db, self.actor)
        return None if rows is None else self._oldest_first(rows)

    def _oldest_first(self, rows: Any) -> Rows:
        return sorted(self._in_project(rows), key=lambda r: str(r["number"]))

    @cached_property
    def _all_rfqs(self) -> Rows | None:
        """For counts and stages: also when this person may not open the RFQ screen."""
        if self._openable_rfqs is not None:
            return self._openable_rfqs
        rows = self.ask("rfqs", self.db, self.actor)
        return None if rows is None else self._oldest_first(rows)

    @cached_property
    def categories(self) -> list[str]:
        """What the category filter offers: the whole catalogue in its own order, as in the
        final design, then what was asked for outside it."""
        known = [str(i["category"]) for i in self._items.values() if i.get("category")]
        return list(dict.fromkeys(known + sorted(set(self._category_of_requisition.values()))))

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
        """Purchase orders, through the RFQ or the called-off requisition each came from."""
        kept = self._in_project(rows)
        if self.category is None:
            return kept
        by_rfq, asked = self._category_of_rfq, self._category_of_requisition
        by_order = {po: asked[req] for req, po in self._called_off.items() if po}
        return [
            r
            for r in kept
            if by_rfq.get(r["rfq_id"] or "", by_order.get(r["id"], OTHER)) == self.category
        ]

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
        """Open, not awarded, and not being bargained over: those have their quotes."""
        return [
            r
            for r in self.rfqs or ()
            if r["status"] == "open" and r["id"] not in self.awarded and not r["in_negotiation"]
        ]

    @cached_property
    def vendor_names(self) -> dict[str, str]:
        refs = self.ask("vendors", self.db, self.actor.org_id) or {}
        return {str(k): v.name for k, v in refs.items()}

    def invited(self, rfq_id: str) -> int:
        if rfq_id not in self._invited:
            found = self.ask("rfq_vendors", self.db, uuid.UUID(rfq_id))
            self._invited[rfq_id] = len(found or ())
        return self._invited[rfq_id]

    # -- where each requisition is -----------------------------------------------------

    @cached_property
    def _order_of_rfq(self) -> dict[str, dict[str, Any]]:
        return {
            o["rfq_id"]: o for o in self.orders or () if o["rfq_id"] and o["status"] in LIVE_ORDER
        }

    @cached_property
    def _rfq_of_requisition(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rfq in self.rfqs or ():
            if rfq["requisition_id"] and rfq["status"] != "cancelled":
                out[rfq["requisition_id"]] = rfq
        return out

    def rfq_stage(self, rfq: dict[str, Any]) -> str:
        award = self.awarded.get(rfq["id"])
        order = self._order_of_rfq.get(rfq["id"])
        if order is not None and order["status"] == "closed":
            return "order_closed"
        if order is not None or award == "approved":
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
            if r["id"] in self._called_off:
                out[r["id"]] = self._bought(self._order_by_id.get(self._called_off[r["id"]]))
                continue
            rfq = self._rfq_of_requisition.get(r["id"])
            if rfq is None:
                out[r["id"]] = "submitted" if r["status"] == "approved" else AWAITING_APPROVAL
                continue
            stage = self.rfq_stage(rfq)
            if stage in ("order_released", "order_closed"):
                out[r["id"]] = self._bought(self._order_of_rfq.get(rfq["id"]))
            elif stage == "final_approval":
                out[r["id"]] = "pending_approval"
            elif stage == "negotiation":
                out[r["id"]] = "negotiation"
            else:
                answered, asked = self.quotes[rfq["id"]], self.invited(rfq["id"])
                all_in = answered and (answered >= asked or rfq["status"] == "closed")
                out[r["id"]] = "quotes_received" if all_in else "rfq_issued"
        return out

    @cached_property
    def _order_by_id(self) -> dict[str, dict[str, Any]]:
        return {o["id"]: o for o in self.orders or ()}

    @staticmethod
    def _bought(order: dict[str, Any] | None) -> str:
        got = (order or {}).get("received")
        return "delivered" if got is not None and got["status"] == "full" else "po_issued"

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
        newest = sorted(self.requisitions, key=lambda r: str(r["created_at"]), reverse=True)
        rows = sorted(newest, key=lambda r: str(r["required_by"]))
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
                "rows": [self._requisition(r) for r in newest if r in soon][:3],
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
        return sorted(
            (r for r in found if r["id"] in mine),
            key=lambda r: str(r["created_at"]),
            reverse=True,
        )

    def rfq_panels(self, minimum: int | None) -> dict[str, Any]:
        if self._openable_rfqs is None or self.rfqs is None:
            return {}
        service = {r["id"] for r in self._all_requisitions or () if r["kind"] == "service"}
        asked = {r["id"]: r["number"] for r in self._all_requisitions or ()}

        def kind(rfq: dict[str, Any]) -> str:
            return "service" if rfq["requisition_id"] in service else "material"

        opened = self.collecting
        shown = self.rfqs[:BOARD_ROWS]
        wants = {r["id"]: r for r in self._all_requisitions or ()}

        def goods(rfq: dict[str, Any]) -> dict[str, str | None]:
            req = wants.get(rfq["requisition_id"] or "", {})
            item = self._items.get(req.get("item_id") or "", {})
            return {"item_code": item.get("code"), "hsn": item.get("hsn") or req.get("sac_code")}

        ready = [r for r in opened if minimum and self.quotes[r["id"]] >= minimum]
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
                    max(0, self.invited(r["id"]) - self.quotes[r["id"]]) for r in opened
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
                        "invited": self.invited(r["id"]),
                        "deadline": r["quotation_deadline"],
                        "stage": stages[r["id"]],
                        **goods(r),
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
                        "invited": self.invited(r["id"]),
                        **goods(r),
                    }
                    for r in ready[:ROWS]
                ],
            },
        }

    @property
    def queue_rows(self) -> Rows:
        return self.waiting_for_rfq or []

    @cached_property
    def _still_coming(self) -> Rows:
        """An order that has fully arrived waits for its bill, not for a delivery."""
        live = [o for o in self.orders or () if o["status"] in OPEN_ORDER]
        coming = [o for o in live if o["received"] is None or o["received"]["status"] != "full"]
        return sorted(coming, key=lambda o: str(o["delivery_due"]))

    def order_panels(self) -> dict[str, Any]:
        if self._openable_orders is None or self.orders is None:
            return {}
        coming = self._still_coming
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

    # -- by department ------------------------------------------------------------------

    def open_by_department(self) -> Counter[str]:
        """Requisitions whose material has not fully arrived."""
        of = {r["id"]: r["department_id"] for r in self.requisitions or ()}
        return Counter(of[i] for i, s in self.stages.items() if s != "delivered" and of[i])

    @cached_property
    def request_of_order(self) -> dict[str, dict[str, Any]]:
        """Purchase order -> the requisition it answers, through its RFQ or its call-off."""
        known = {r["id"]: r for r in self.requisitions or ()}
        by_rfq = {r["id"]: r["requisition_id"] for r in self.rfqs or ()}
        by_order = {po: req for req, po in self._called_off.items() if po}
        found = (
            (o["id"], known.get(by_rfq.get(o["rfq_id"] or "") or by_order.get(o["id"], "")))
            for o in self.orders or ()
        )
        return {po: request for po, request in found if request is not None}

    def coming(self, wanted: Callable[[dict[str, Any]], bool]) -> Rows | None:
        """Orders still to arrive whose requisition is one of these, the earliest first."""
        if self._openable_orders is None:
            return None
        of = self.request_of_order
        rows = [o for o in self._still_coming if o["id"] in of and wanted(of[o["id"]])]
        return [
            {**self._delivery(o), "items": [i["description"] for i in o["items"]]} for o in rows
        ]

    def committed_by_department(self) -> dict[str, int] | None:
        """Orders placed, before GST, for the department whose requisition each answers."""
        if self.orders is None or self.requisitions is None:
            return None
        out: dict[str, int] = {}
        for o in self.orders:
            dept = self.request_of_order.get(o["id"], {}).get("department_id")
            if dept and o["status"] in LIVE_ORDER:
                out[dept] = out.get(dept, 0) + int(o["landed_value_paise"])
        return out

    # -- what the CEO is told about -------------------------------------------------------

    def attention(
        self,
        overdue: Rows,
        invoices: Rows | None,
        minimum: int = 1,
        names: dict[str, str] | None = None,
    ) -> Rows:
        """High: planned materials past their RFQ date (three a project) and late orders.
        Medium: lowest quotes above the CAPEX rate and bills that fail the three-way match."""
        out: Rows = []
        shown: Counter[str] = Counter()
        for i in sorted(overdue, key=lambda i: int(i["days_to_release"])):
            shown[i["project_id"]] += 1
            if shown[i["project_id"]] <= OVERDUE_EACH:
                out.append(
                    {
                        "severity": "high",
                        "kind": "overdue_item",
                        "name": i["item_code"],
                        "about": i["description"],
                        "days": -int(i["days_to_release"]),
                        "project_id": i["project_id"],
                        "project": self.codes.get(i["project_id"]),
                        "department": (names or {}).get(i["department_id"]),
                    }
                )
        panels = self.order_panels()
        out += [
            {
                "severity": "high",
                "kind": "late_order",
                "id": o["id"],
                "name": o["number"],
                "about": o["vendor"],
                "days": o["days_late"],
            }
            for o in (panels["late_orders"]["rows"] if panels else ())
        ]
        for rfq in self._openable_rfqs or ():
            if rfq["status"] not in ("open", "closed") or rfq["id"] in self.awarded:
                continue
            if self.quotes[rfq["id"]] < minimum:
                continue
            found = self.ask("comparison", self.db, self.actor, uuid.UUID(rfq["id"]))
            capex = (found or {}).get("references", {}).get("capex_rate_paise")
            first = next((q for q in (found or {}).get("quotes", ()) if q["rank"] == 1), None)
            if capex and first and int(first["landed_rate_paise"]) > capex:
                over = int(first["landed_rate_paise"]) - capex
                out.append(
                    {
                        "severity": "medium",
                        "kind": "above_capex",
                        "id": rfq["id"],
                        "name": rfq["number"],
                        "about": rfq["description"],
                        "above_bp": round(over * 10_000 / capex),
                    }
                )
        for bill in invoices or ():
            if bill["status"] not in ("mismatch", "submitted"):
                continue
            if bill["status"] == "submitted":
                checked = self.ask("invoice_match", self.db, uuid.UUID(str(bill["id"])))
                if checked is None or checked["pass"]:
                    continue
            out.append(
                {
                    "severity": "medium",
                    "kind": "invoice_mismatch",
                    "id": bill["id"],
                    "name": bill["invoice_no"],
                    "about": bill["vendor_name"],
                }
            )
        return out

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

        def match(invoice: dict[str, Any]) -> str:
            """Before Accounts has verified it, what the check would say now."""
            if invoice["status"] != "submitted":
                return "mismatch" if invoice["status"] == "mismatch" else "passed"
            found = self.ask("invoice_match", self.db, uuid.UUID(str(invoice["id"])))
            return "not_checked" if found is None else "passed" if found["pass"] else "mismatch"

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
                        "match": match(i),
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
            o
            for o in orders
            if o["status"] in SERVICE_PLACED
            and (o["project_id"] is None or str(o["project_id"]) in self.codes)
        ]
        if not placed:
            return {}
        placed.sort(key=lambda o: str(o["order_no"]))
        waiting = [o for o in placed if o["bills_waiting"] or o["accrued_paise"]]
        active = [o for o in placed if o["status"] not in ("completed", "closed")]

        def total(key: str) -> int:
            return sum(int(o[key]) for o in placed)

        return {
            "service_board": {
                "orders": len(placed),
                "active": len(active),
                "equipment": total("equipment"),
                # with GST, as the bills are
                "value_paise": total("total_paise"),
                "billed_paise": total("billed_total_paise"),
                "unbilled_paise": max(0, total("total_paise") - total("billed_total_paise")),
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
