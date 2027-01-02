"""Application factory."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from decimal import Decimal
from functools import partial
from importlib import import_module
from typing import Any

from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings, validate_for_environment
from app.core.db import remembered
from app.core.errors import NotAvailable
from app.core.modules import ModuleRegistry
from app.core.principal import Authenticator, Principal
from app.core.registry_state import set_registry
from app.integrations.messaging import Messaging, build_messaging

# Platform modules: always installed, always available.
PLATFORM_PACKAGES: tuple[str, ...] = (
    "app.platform.organisations",
    "app.platform.audit",
    "app.platform.identity",
    "app.platform.access",
    "app.platform.entitlements",
    "app.platform.jobs",
    "app.platform.onboarding",
    "app.platform.documents",
    "app.platform.workflow",
    "app.platform.history",
    "app.platform.notifications",
    "app.platform.relay",
    "app.platform.projects",
    "app.platform.project_teams",
    "app.platform.ai_gateway",
)

# Optional (licensable) modules are added here as they are built.
OPTIONAL_PACKAGES: tuple[str, ...] = (
    "app.modules.vendors",
    "app.modules.materials",
    "app.modules.payables",
    "app.modules.service_orders",
    "app.modules.services",
    "app.modules.requisitions",
    "app.modules.capex",
    "app.modules.costing",
    "app.modules.client_billing",
    "app.modules.reconciliation",
    "app.modules.schedule",
    "app.modules.rfq",
    "app.modules.quotations",
    "app.modules.purchase_orders",
    "app.modules.vendor_portal",
    "app.modules.reporting",
    "app.modules.inventory",
    "app.modules.market_rates",
    "app.modules.receiving",
    "app.modules.invoices",
    "app.modules.analytics",
    "app.modules.planner",
    "app.modules.bulk_orders",
    "app.modules.negotiation",
    "app.modules.procurement_assistant",
)

API_PREFIX = "/api/v1"


def wire_project_directory(registry: ModuleRegistry) -> None:
    """Join Material Master and Service Master to the projects module.

    Each of them asks "does this project exist in this company?" through a port rather
    than inventing a lookup, and refuses project work while nobody answers it. They cannot
    import `projects` and `projects` cannot import them: they are optional modules and
    `projects` is platform, which the module boundary forbids in both directions. The
    composition root is the one place that may know about both, so it joins them here.

    The answer is read under the caller's own row-level security, so it can only ever
    confirm a project of the caller's own company.
    """
    from app.platform.projects.public import exists as project_exists

    def check(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return project_exists(db, project_id)

    for module_id in ("materials", "services"):
        if module_id in registry.modules:
            public = import_module(f"{registry.modules[module_id].package}.public")
            public.register_project_directory(check)


def wire_project_stores(registry: ModuleRegistry) -> None:
    """Join the Project Teams screen to the stores and sites of the Inventory module.

    Screen 8 lists a project's sites and stores beside its team, and those belong to
    `inventory` (ownership question O-6). `project_teams` is platform and `inventory` is
    optional, so neither may import the other; the composition root joins them, and the
    screen asks through its store directory port.

    Where `inventory` is not installed nothing is registered. Where it is, the licence is
    checked for the company that is asking, and a company without it gets `None`, which the
    screen reports as "stores not available" while still showing the team. The stores
    themselves are read under the caller's own row-level security, so only the caller's own
    company is ever named.
    """
    if "inventory" not in registry.modules or "project_teams" not in registry.modules:
        return
    from app.modules.inventory.public import CAPABILITY as INVENTORY
    from app.modules.inventory.public import stores_of
    from app.platform.entitlements.public import is_available
    from app.platform.project_teams.public import register_store_directory

    def stores(
        db: Session, org_id: uuid.UUID, project_id: uuid.UUID
    ) -> list[dict[str, Any]] | None:
        if not is_available(db, org_id, INVENTORY):
            return None
        return [
            {"id": store.id, "name": store.name, "kind": store.kind, "active": store.active}
            for store in stores_of(db, project_id)
        ]

    register_store_directory(stores)


def wire_vendor_expiry_reminders(registry: ModuleRegistry) -> None:
    """Let the Notification Center find a buying company's vendors, for the automatic
    certificate-expiry reminder job.

    The job visits each vendor in turn and asks the ordinary scan what that vendor's own
    team should be told (founder decision V10). It needs the list of vendors, which
    belongs to `vendors`; `notifications` is platform and `vendors` is optional, so
    neither may import the other (ADR-0013, boundary rule 2), and the composition root
    joins them as it already does for Project Teams and for the Negotiation alerts.

    `party_refs` is this company's vendors at **any** relationship status, read under the
    company's own row-level security, so no status rule is copied into the Notification
    Center. Where `vendors` is not installed nothing is registered and the job does
    nothing at all.
    """
    if "vendors" not in registry.modules:
        return
    from app.modules.vendors.public import party_refs
    from app.platform.notifications.public import register_vendor_directory

    def vendors_of(db: Session, buyer_org_id: uuid.UUID) -> list[uuid.UUID]:
        return list(party_refs(db, buyer_org_id))

    register_vendor_directory(vendors_of)


def wire_negotiation_alerts(registry: ModuleRegistry) -> None:
    """Let the Notification Center prove a vendor really was invited to a round.

    Negotiation publishes `negotiation.round_started` with the vendors it invited, and the
    Notification Center turns that into an alert in each vendor's own company. The payload
    is the publisher's data, not proof, so the alert is sent only to a vendor whose own
    context shows the round. That proof is Negotiation's `vendor_requests`, and
    `notifications` is platform while `negotiation` is optional, so neither may import the
    other (ADR-0013, boundary rule 2). The composition root joins them.

    Where `negotiation` is not installed nothing is registered, and the handler then sends
    nothing at all rather than trusting the payload. The reader runs in the vendor's own
    tenant context, so Negotiation's row-level security decides what it can see.
    """
    if "negotiation" not in registry.modules:
        return
    from app.modules.negotiation.public import vendor_requests
    from app.platform.notifications.public import register_vendor_round_reader

    register_vendor_round_reader(vendor_requests)


def committed_reader(
    registry: ModuleRegistry, *, goods_only: bool = False
) -> Callable[..., dict[str, Any] | None]:
    """What a company has committed, ex-GST as a budget is: its purchase orders, its service
    orders, and what each project had bought before this system was used.

    With `goods_only`, service orders are left out while the company has purchase orders: the
    Dashboard shows contracted work in a section of its own.

    An award for work becomes a service order and no purchase order, so nothing is counted
    twice. Each module is asked only when the company has it; None when it has neither,
    which the screens show as "not recorded" and never as zero.
    """
    from app.platform.entitlements.public import is_available

    def committed(
        db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
    ) -> dict[str, Any] | None:
        parts: list[dict[str, Any]] = []
        if "purchase_orders" in registry.modules:
            from app.modules.purchase_orders import public as orders

            if is_available(db, actor.org_id, orders.CAPABILITY):
                parts.append(orders.committed(db, actor, project_id=project_id))
        if "service_orders" in registry.modules and not (goods_only and parts):
            from app.modules.service_orders import public as services

            if is_available(db, actor.org_id, services.CAPABILITY):
                everything = "purchase_orders.view_all" in actor.permissions
                found = services.committed(db, actor, everything=everything, project_id=project_id)
                for r in (*found["projects"], *found["by_month"]):
                    r["committed_paise"] = r["committed_ex_gst_paise"]
                parts.append(found)
        if not parts:
            return None
        parts.append(_opening_part(registry, db, actor, project_id))
        out: dict[str, Any] = {}
        for name, key in (("projects", "project_id"), ("by_month", "month")):
            rows: dict[str, dict[str, Any]] = {}
            for part in parts:
                for r in part[name]:
                    row = rows.setdefault(r[key], {key: r[key], "orders": 0, "committed_paise": 0})
                    row["orders"] += r["orders"]
                    row["committed_paise"] += r["committed_paise"]
            out[name] = [rows[k] for k in sorted(rows)]
        out["total_committed_paise"] = sum(p["committed_paise"] for p in out["projects"])
        return out

    return committed


def _opening_part(
    registry: ModuleRegistry, db: Session, actor: Principal, project_id: uuid.UUID | None
) -> dict[str, Any]:
    """The opening figures of the projects this person sees, in the shape of `committed`."""
    found = opening_figures(registry, db, actor)
    kept = {p: o for p, o in found.items() if project_id is None or p == str(project_id)}
    return {
        "projects": [
            {"project_id": p, "orders": o["orders"], "committed_paise": o["committed_paise"]}
            for p, o in kept.items()
        ],
        "by_month": [{"orders": 0, **m} for o in kept.values() for m in o["by_month"]],
    }


def opening_figures(
    registry: ModuleRegistry, db: Session, actor: Principal
) -> dict[str, dict[str, Any]]:
    from app.platform.entitlements.public import is_available
    from app.platform.projects.public import listing

    if "capex" not in registry.modules:
        return {}
    from app.modules.capex import public as capex

    if not is_available(db, actor.org_id, capex.CAPABILITY):
        return {}
    figures = capex.openings(db)
    if not figures:
        return {}
    seen = {str(p.id) for p in listing(db, actor)}
    return {p: o for p, o in figures.items() if p in seen}


def wire_reference_rates(registry: ModuleRegistry) -> None:
    """Join the comparative statement to the project's tender, CAPEX and market rates.

    The statement shows those three beside each quote, and they live on Savitri's material
    and service project lines. `quotations` must not read her tables, and neither module
    may import the other, so the composition root joins them: it finds the project line the
    RFQ's requisition came from and hands back that line's rates.

    Where a company has neither Master licensed, or the requisition was raised without a
    project line, the rates come back empty and the statement names them as not available.
    It never shows a zero, which would read as a free item.
    """
    if "quotations" not in registry.modules:
        return
    from app.modules.quotations.public import register_reference_rates
    from app.modules.requisitions.public import get as get_requisition
    from app.platform.entitlements.public import is_available

    def market_rate(
        db: Session, actor: Principal, module_id: str, line: dict[str, Any]
    ) -> int | None:
        """The official index's rupee rate where the company linked this material to it
        (Market Rate Intelligence, MR-1); else the benchmark rate typed in the Master."""
        typed: int | None = line.get("benchmark_rate_paise")
        if module_id != "materials" or "market_rates" not in registry.modules:
            return typed
        from app.modules.market_rates import public as market

        if not is_available(db, actor.org_id, market.CAPABILITY):
            return typed
        return market.rate_of(db, uuid.UUID(str(line["item_id"])), typed) or typed

    def rates(db: Session, actor: Principal, rfq: dict[str, Any]) -> dict[str, int | None]:
        requisition: dict[str, Any] = {}
        if rfq.get("bulk"):  # no requisition; its contract names the project's material line
            line_id = rfq["bulk"].get("project_line_id")
        else:
            try:
                requisition = get_requisition(db, actor, uuid.UUID(str(rfq["requisition_id"])))
            except NotAvailable:
                return {}  # the requisition is gone or out of this person's reach: no rates
            line_id = requisition.get("project_line_id")
        if line_id is None:
            return {}
        module_id = "services" if requisition.get("kind") == "service" else "materials"
        if module_id not in registry.modules:
            return {}
        public = import_module(f"{registry.modules[module_id].package}.public")
        project_id = uuid.UUID(str(rfq["project_id"]))
        for line in public.project_items(db, actor, project_id):
            if str(line["id"]) == str(line_id):
                return {
                    "tender_rate_paise": line.get("tender_rate_paise"),
                    "capex_rate_paise": line.get("capex_rate_paise"),
                    "market_rate_paise": market_rate(db, actor, module_id, line),
                }
        return {}

    register_reference_rates(rates)


def wire_analytics(registry: ModuleRegistry) -> None:
    """Give the roll-up its readers, one per installed module that owns a figure it shows.

    This is here, and not inside `analytics`, on purpose. The Dashboard and the CEO Summary
    draw on a dozen modules, and a module may not import another unless it declares it as a
    hard dependency - which would make a licence for the dashboard a licence for everything
    it can show. So the wiring happens once at start-up, from whatever this installation
    actually has: each reader is that module's own public function, nothing more. A module
    that is not installed registers nothing, its panels do not appear, and the screen's
    `not_available` names it.
    """
    if "analytics" not in registry.modules:
        return
    from app.modules.analytics.public import register
    from app.platform.organisations.public import sourcing_rules
    from app.platform.projects.public import departments as project_departments
    from app.platform.projects.public import listing as project_listing

    def projects(db: Session, actor: Principal) -> list[dict[str, Any]]:
        return [
            {
                "id": str(p.id),
                "code": p.code,
                "name": p.name,
                "business_model": p.business_model,
                "status": p.status,
                "contract_value_paise": p.contract_value_paise,
                "duration_months": p.duration_months,
                "start_date": p.start_date.isoformat() if p.start_date else None,
            }
            for p in project_listing(db, actor)
        ]

    register("projects", projects)
    register("departments", project_departments)
    register("sourcing_rules", sourcing_rules)

    def public_of(module_id: str) -> Any:
        if module_id not in registry.modules:
            return None
        return import_module(f"{registry.modules[module_id].package}.public")

    capex = public_of("capex")
    if capex is not None:
        register("capex_plans", capex.plans)
        register("tender_risk", capex.tender_risk_counts)

    requisitions = public_of("requisitions")
    if requisitions is not None:
        register("requisitions", requisitions.summary)

    rfq = public_of("rfq")
    if rfq is not None:
        register("rfqs", rfq.listing)
        # The same list as the "Requisition queue" tab, so the two never disagree.
        register("awaiting_rfq", rfq.queue)
    elif requisitions is not None:
        register("awaiting_rfq", requisitions.approved_for_rfq)

    quotations = public_of("quotations")
    if quotations is not None:
        register("quote_counts", quotations.quote_counts)

    orders = public_of("purchase_orders")
    if orders is not None:
        register("po_counts", orders.counts)
        register("po_listing", orders.listing)

    # The screens' "committed" figure. Contracted work has its own section there.
    if orders is not None or "service_orders" in registry.modules:
        register("po_committed", committed_reader(registry, goods_only=True))
    register("openings", partial(opening_figures, registry))

    bulk_orders = public_of("bulk_orders")
    if bulk_orders is not None:
        register("called_off", bulk_orders.called_off)

    vendors = public_of("vendors")
    if vendors is not None:
        register("vendors", vendors.party_refs)

    # `workflow` is a platform module, so it is always installed; the readers are
    # registered here all the same, so that every figure on these two screens arrives
    # the same way and an installation without the engine simply shows no box.
    if "workflow" in registry.modules:
        from app.platform.workflow.public import approvals_summary, waiting_for

        register("approvals", approvals_summary)
        register("approvals_mine", waiting_for)

    # The figures below are company-wide or commercial on their own screens, so holding the
    # dashboard permission is not enough: each needs its owner's licence and permission too.
    from app.core.errors import NotAvailable
    from app.platform.entitlements.public import available_capabilities

    def gated(name: str, module: Any, read: Callable[..., Any], *permissions: str) -> None:
        def reader(db: Session, actor: Principal, *of: Any, **narrowed: Any) -> Any:
            if not actor.permissions.intersection(permissions):
                raise NotAvailable()
            if module.CAPABILITY not in available_capabilities(db, actor.org_id):
                raise NotAvailable()
            return read(db, actor, *of, **narrowed)

        register(name, reader)

    # The Dashboard's lists name records and vendors, which its count boxes do not.
    if requisitions is not None:
        see_all = ("requisitions.view", "requisitions.view_all")
        gated("requisition_list", requisitions, requisitions.listing, *see_all)
    if rfq is not None:
        gated("rfq_list", rfq, rfq.listing, "rfq.view", "rfq.view_all")
        register("rfq_vendors", rfq.vendors_of)
    if quotations is not None:
        see_all = ("quotations.view", "quotations.view_all")
        gated("comparison", quotations, quotations.comparison, *see_all)
        register("quoted_vendors", quotations.quoted_vendors)
        register("award_statuses", quotations.award_statuses)
    if orders is not None:
        see_all = ("purchase_orders.view", "purchase_orders.view_all")
        gated("order_list", orders, orders.listing, *see_all)
        register("order_lines", orders.po_lines)
    materials = public_of("materials")
    if materials is not None:
        register("items", materials.item_briefs)

    invoices = public_of("invoices")
    if invoices is not None:
        gated("invoices", invoices, invoices.listing, "invoices.view", "invoices.verify")
        register("invoice_match", invoices.match)

    payables = public_of("payables")
    if payables is not None:
        gated("payables", payables, payables.bills_summary, "payables.view")

    service_orders = public_of("service_orders")
    if service_orders is not None:
        gated(
            "service_orders",
            service_orders,
            lambda db, actor, **narrowed: service_orders.list_orders(db, **narrowed),
            "service_orders.view",
        )

    inventory = public_of("inventory")
    if inventory is not None:
        gated("stock", inventory, inventory.stock_overview, "inventory.view")

    negotiation = public_of("negotiation")
    if negotiation is not None:
        gated("negotiations", negotiation, negotiation.listing, "negotiation.view")

    reporting = public_of("reporting")
    if reporting is not None:
        see = "reporting.reports.view"
        gated("performance", reporting, reporting.management_figures, see)
        gated("savings", reporting, savings_only(reporting), see, "quotations.award")
        # Each chart checks its own screen's permission.
        gated(
            "charts",
            reporting,
            reporting.dashboard_charts,
            see,
            "quotations.view",
            "quotations.view_all",
            "vendors.view",
        )
        gated("past_purchases", reporting, reporting.purchases_by_year, "reporting.view")

    planner = public_of("planner")
    if planner is not None:

        def plan(
            db: Session, actor: Principal, *, project_id: uuid.UUID | None = None
        ) -> list[dict[str, Any]]:
            out = []
            for p in project_listing(db, actor):
                if project_id is None or p.id == project_id:
                    found = planner.plan(db, actor, p.id)
                    late = [i for i in found["items"] if i["status"] == "overdue"]
                    out.append({**found["counts"], "project_id": str(p.id), "overdue": late})
            return out

        gated("plan", planner, plan, "planner.view")


def savings_only(reporting: Any) -> Callable[..., Any]:
    """The saving against tender rates without the vendors' scores beside it."""

    def read(db: Session, actor: Principal, **narrowed: Any) -> dict[str, Any]:
        found = reporting.management_figures(db, actor, **narrowed)
        kpis = {"savings_vs_tender_paise": found["kpis"]["savings_vs_tender_paise"]}
        return {"kpis": kpis, "savings_by_project": found["savings_by_project"]}

    return read


def wire_reports(registry: ModuleRegistry) -> None:
    """Give Analytics & Reports its readers from CAPEX, Material Master and Receive Material.

    `reporting` depends on the buying chain but not on these three, which a company buys
    separately; a reader answers None for a company that has not licensed its module, and
    the report or figure that needs it says it is not available.
    """
    if "reporting" not in registry.modules:
        return
    from app.modules.reporting.readers import register
    from app.platform.entitlements.public import is_available

    if "capex" in registry.modules:
        from app.modules.capex.public import CAPABILITY as CAPEX
        from app.modules.capex.public import plans

        def capex_plans(db: Session, actor: Principal) -> list[dict[str, Any]] | None:
            return plans(db) if is_available(db, actor.org_id, CAPEX) else None

        register("capex_plans", capex_plans)
        register("openings", partial(opening_figures, registry))

    if "materials" in registry.modules:
        from app.modules.materials.public import CAPABILITY as MATERIALS
        from app.modules.materials.public import item_briefs, project_items
        from app.modules.materials.public import openings as quantities_before

        def items(db: Session, actor: Principal) -> dict[str, dict[str, str | None]] | None:
            return item_briefs(db) if is_available(db, actor.org_id, MATERIALS) else None

        def material_openings(db: Session, actor: Principal) -> dict[str, dict[str, Any]] | None:
            return quantities_before(db) if is_available(db, actor.org_id, MATERIALS) else None

        register("items", items)
        register("material_openings", material_openings)

        def project_materials(
            db: Session, actor: Principal, project_id: uuid.UUID
        ) -> list[dict[str, Any]] | None:
            if not is_available(db, actor.org_id, MATERIALS):
                return None
            return project_items(db, actor, project_id)

        register("project_materials", project_materials)

    if "services" in registry.modules:
        from app.modules.services import public as service_master

        def project_services(
            db: Session, actor: Principal, project_id: uuid.UUID
        ) -> list[dict[str, Any]] | None:
            if not is_available(db, actor.org_id, service_master.CAPABILITY):
                return None
            lines = service_master.project_items(db, actor, project_id)
            for line in lines:
                line["awarded"] = service_master.awarded_quantities(db, uuid.UUID(line["id"]))
            return lines

        register("project_services", project_services)

    if "bulk_orders" in registry.modules:
        from app.modules.bulk_orders import public as bulk

        def called_off(
            db: Session, actor: Principal, requisition_ids: list[uuid.UUID]
        ) -> dict[str, str] | None:
            if not is_available(db, actor.org_id, bulk.CAPABILITY):
                return None
            found = bulk.called_off(db, requisition_ids)
            return {str(req): str(po or "") for req, po in found.items()}

        register("called_off", called_off)

    if "receiving" in registry.modules:
        from app.modules.receiving.public import CAPABILITY as RECEIVING
        from app.modules.receiving.public import deliveries_by_order, received_by_order

        def received(db: Session, actor: Principal) -> dict[str, str] | None:
            if not is_available(db, actor.org_id, RECEIVING):
                return None
            return received_by_order(db)

        def deliveries(db: Session, actor: Principal) -> dict[str, list[dict[str, str]]] | None:
            if not is_available(db, actor.org_id, RECEIVING):
                return None
            return deliveries_by_order(db)

        register("received", received)
        register("deliveries", deliveries)

    if "service_orders" in registry.modules:
        from app.modules.service_orders import public as services

        def service_committed(db: Session, actor: Principal) -> dict[str, int] | None:
            if not is_available(db, actor.org_id, services.CAPABILITY):
                return None
            found = services.committed(db, actor)["projects"]
            return {r["project_id"]: r["committed_ex_gst_paise"] for r in found}

        register("service_committed", service_committed)

    if "negotiation" in registry.modules:
        from app.modules.negotiation.public import CAPABILITY as NEGOTIATION
        from app.modules.negotiation.public import dates as rfq_negotiation_dates
        from app.modules.negotiation.public import in_negotiation as rfq_in_negotiation

        def in_negotiation(db: Session, actor: Principal, rfq_id: uuid.UUID | None) -> bool | None:
            """None without the licence; with `rfq_id` None, False (licensed, nothing asked)."""
            if not is_available(db, actor.org_id, NEGOTIATION):
                return None
            return False if rfq_id is None else rfq_in_negotiation(db, uuid.UUID(str(rfq_id)))

        def negotiation_dates(db: Session, actor: Principal) -> dict[str, tuple[Any, Any]]:
            if not is_available(db, actor.org_id, NEGOTIATION):
                return {}
            return rfq_negotiation_dates(db)

        register("negotiation_dates", negotiation_dates)
        register("in_negotiation", in_negotiation)


def wire_market_rates(registry: ModuleRegistry) -> None:
    """Give Market Rate Intelligence the rupee figures its two lower panels compare.

    "Vendor quotes vs market benchmark" and "Source comparison" set a material's
    benchmark (typed into Material Master) beside what was paid (Purchase Orders) and what
    vendors now quote (Quotations). `market_rates` depends on none of these, so each
    reader is registered here and answers None for a company without that licence.
    """
    if "market_rates" not in registry.modules:
        return
    from app.modules.market_rates.benchmarks import register
    from app.platform.entitlements.public import is_available
    from app.platform.projects.public import listing as project_listing

    if "materials" in registry.modules:
        from app.modules.materials.public import CAPABILITY as MATERIALS
        from app.modules.materials.public import project_items

        def lines(db: Session, actor: Principal) -> list[dict[str, Any]] | None:
            if not is_available(db, actor.org_id, MATERIALS):
                return None
            out = []
            for project in project_listing(db, actor):
                for line in project_items(db, actor, project.id):
                    out.append({**line, "project_code": project.code})
            return out

        register("lines", lines)

    if "purchase_orders" in registry.modules:
        from decimal import ROUND_HALF_UP, Decimal

        from app.modules.purchase_orders.public import CAPABILITY as ORDERS
        from app.modules.purchase_orders.public import listing as po_listing
        from app.modules.purchase_orders.public import po_lines

        def purchases(db: Session, actor: Principal) -> dict[str, list[dict[str, Any]]] | None:
            """What each material was bought at, newest first: the landed (ex-GST) rate,
            freight spread over the order's lines by basic value."""
            if not is_available(db, actor.org_id, ORDERS):
                return None
            out: dict[str, list[dict[str, Any]]] = {}
            for po in po_listing(db, actor):
                if po["status"] not in ("issued", "acknowledged", "closed"):
                    continue  # a cancelled order was never bought
                basic = Decimal(po["basic_value_paise"] or 0)
                for line in po_lines(db, uuid.UUID(po["id"])):
                    qty = Decimal(line["quantity"])
                    if (
                        line["item_kind"] != "material"
                        or not line["item_ref"]
                        or not basic
                        or not qty
                    ):
                        continue
                    landed = Decimal(line["basic_value_paise"]) / basic * po["landed_value_paise"]
                    out.setdefault(line["item_ref"], []).append(
                        {
                            "date": po["issued_at"][:10],
                            "unit_rate_paise": int(
                                (landed / qty).quantize(Decimal(1), ROUND_HALF_UP)
                            ),
                            "po_number": po["number"],
                            "vendor_org_id": po["vendor_org_id"],
                        }
                    )
            for history in out.values():
                history.sort(key=lambda h: (h["date"], h["po_number"]), reverse=True)
            return out

        register("purchases", purchases)

    if "quotations" in registry.modules:
        from app.modules.quotations.public import CAPABILITY as QUOTATIONS
        from app.modules.quotations.public import comparison
        from app.modules.requisitions.public import listing as requisition_listing
        from app.modules.rfq.public import listing as rfq_listing
        from app.modules.vendors.public import party_refs

        def quotes(db: Session, actor: Principal) -> dict[str, dict[str, Any]] | None:
            """The recommended (L1) quote of the newest RFQ per material that has ranked
            quotes and no award yet (prototype `bestQuote`)."""
            if not is_available(db, actor.org_id, QUOTATIONS):
                return None
            item_of = {r["id"]: r["item_id"] for r in requisition_listing(db, actor)}
            names = {str(k): v.name for k, v in party_refs(db, actor.org_id).items()}
            out: dict[str, dict[str, Any]] = {}
            for rfq in rfq_listing(db, actor):  # newest first
                item = item_of.get(rfq["requisition_id"])
                if not item or item in out or rfq["status"] not in ("open", "closed"):
                    continue
                try:
                    cmp = comparison(db, actor, uuid.UUID(rfq["id"]))
                except NotAvailable:
                    continue
                if cmp["award"] is not None:
                    continue
                l1 = next((q for q in cmp["quotes"] if q.get("rank") == 1), None)
                if l1 is None:
                    continue  # nothing ranked yet (BR-304: sealed until the deadline)
                out[item] = {
                    "unit_rate_paise": int(l1["landed_rate_paise"]),
                    "vendor": names.get(str(l1["vendor_org_id"]), ""),
                    "rfq_number": rfq["number"],
                }
            return out

        register("quotes", quotes)


def wire_vendor_portal(registry: ModuleRegistry) -> None:
    """Give the Vendor Portal the received and invoiced quantities of the vendor's orders.

    Receive Material and purchase invoices are optional; the portal does not depend on
    them. Each reader checks the buying company's licence and answers None without it, so
    the portal shows the figure as unknown rather than zero.
    """
    if "vendor_portal" not in registry.modules:
        return
    from app.modules.vendor_portal.progress import register
    from app.platform.entitlements.public import is_available

    if "receiving" in registry.modules:
        from app.modules.receiving.public import CAPABILITY as RECEIVING
        from app.modules.receiving.public import deliveries_by_order, received_by_order

        def received(db: Session, company: uuid.UUID, po_ids: list[str]) -> dict[str, str] | None:
            if not is_available(db, company, RECEIVING):
                return None
            return {k: str(v) for k, v in received_by_order(db, po_ids).items()}

        def deliveries(
            db: Session, company: uuid.UUID, po_ids: list[str]
        ) -> dict[str, list[dict[str, str]]] | None:
            if not is_available(db, company, RECEIVING):
                return None
            return deliveries_by_order(db, po_ids)

        register("received", received)
        register("deliveries", deliveries)

    if "invoices" in registry.modules:
        from app.modules.invoices.public import CAPABILITY as INVOICES
        from app.modules.invoices.public import for_vendor as invoices_for_vendor
        from app.modules.invoices.public import invoiced_by_order

        def invoiced(db: Session, company: uuid.UUID, po_ids: list[str]) -> dict[str, str] | None:
            if not is_available(db, company, INVOICES):
                return None
            return invoiced_by_order(db, po_ids)

        register("invoiced", invoiced)
        register("my_invoices", invoices_for_vendor)

    if "negotiation" in registry.modules:
        from app.modules.negotiation.public import vendor_requests

        register("negotiation_requests", vendor_requests)


def wire_bulk_orders(registry: ModuleRegistry) -> None:
    """Join Bulk Orders to the optional modules it reads from and that read from it.

    - Inventory & Assets gives the sites and stores of a project; without it, or without its
      licence, a project takes its allocation as one site. Inventory asks Bulk Orders before
      a site is switched off (BR-007).
    - Purchase invoices give what was invoiced and paid on each call-off PO ("Billing by
      site"); without them those figures are None.
    - Analytics & Reports reads the bulk order utilisation report.

    None of these depends on another, so only the composition root may join them. Each
    reader checks the company's licence.
    """
    if "bulk_orders" not in registry.modules:
        return
    from app.modules.bulk_orders.public import CAPABILITY as BULK
    from app.modules.bulk_orders.public import (
        register_invoices,
        register_requisitions,
        register_sites,
        site_in_use,
        utilisation,
    )
    from app.platform.entitlements.public import is_available

    if "rfq" in registry.modules:
        from app.modules.rfq import public as rfq

        def waiting(db: Session, actor: Principal) -> list[dict[str, Any]]:
            return rfq.queue(db, actor) if is_available(db, actor.org_id, rfq.CAPABILITY) else []

        register_requisitions(waiting)

    if "inventory" in registry.modules:
        from app.modules.inventory.public import CAPABILITY as INVENTORY
        from app.modules.inventory.public import register_site_guard, stores_of

        def sites(
            db: Session, org_id: uuid.UUID, project_id: uuid.UUID
        ) -> list[dict[str, Any]] | None:
            if not is_available(db, org_id, INVENTORY):
                return None
            found = [
                {"id": s.id, "name": s.name, "kind": s.kind, "active": s.active}
                for s in stores_of(db, project_id)
            ]
            return found or None  # a project with no sites listed is one site

        def guard(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> str | None:
            if not is_available(db, org_id, BULK):
                return None
            return site_in_use(db, store_id)

        register_sites(sites)
        register_site_guard(guard)

    if "invoices" in registry.modules:
        from app.modules.invoices.public import CAPABILITY as INVOICES
        from app.modules.invoices.public import billed_by_order

        def billed(
            db: Session, org_id: uuid.UUID, po_ids: list[str]
        ) -> dict[str, dict[str, int]] | None:
            if not is_available(db, org_id, INVOICES):
                return None
            return billed_by_order(db, po_ids)

        register_invoices(billed)

    if "reporting" in registry.modules:
        from app.modules.reporting.readers import register as register_report_reader

        def bulk(db: Session, actor: Principal) -> list[dict[str, Any]] | None:
            if not is_available(db, actor.org_id, BULK):
                return None
            return utilisation(db, actor)

        register_report_reader("bulk_utilisation", bulk)


def wire_planner(registry: ModuleRegistry) -> None:
    """Give the procurement plan the two things it reads but must not require.

    Material Master says what materials a project has; Requisitions says what has already
    been asked for, so a row somebody has acted on stops being chased. A company can plan
    without either, so both are registered here and answer None without that licence.
    """
    if "planner" not in registry.modules:
        return
    from app.modules.planner.public import register_project_lines, register_requisitions
    from app.platform.entitlements.public import is_available

    if "materials" in registry.modules:
        from app.modules.materials.public import CAPABILITY as MATERIALS
        from app.modules.materials.public import project_items

        def lines(
            db: Session, actor: Principal, project_id: uuid.UUID
        ) -> list[dict[str, Any]] | None:
            if not is_available(db, actor.org_id, MATERIALS):
                return None
            return project_items(db, actor, project_id)

        register_project_lines(lines)

    if "requisitions" in registry.modules:
        from app.modules.requisitions.public import CAPABILITY as REQUISITIONS
        from app.modules.requisitions.public import listing as requisition_listing

        def asked_for(
            db: Session, actor: Principal, project_id: uuid.UUID
        ) -> list[dict[str, Any]] | None:
            if not is_available(db, actor.org_id, REQUISITIONS):
                return None
            return requisition_listing(db, actor, project_id=project_id)

        register_requisitions(asked_for)


def wire_assistant(registry: ModuleRegistry) -> None:
    """Give the AI Procurement Assistant what it may read, and the gate on each.

    A public function scopes its rows to the person's projects, but whether they may open
    that module's screen at all is checked in the module's own route, which a call from the
    assistant does not pass. So each source is registered **with** the licence and the
    permissions that route accepts, and the assistant checks both before every read.
    """
    if "procurement_assistant" not in registry.modules:
        return
    from app.modules.procurement_assistant.public import register, register_action
    from app.platform.projects.public import listing as project_listing
    from app.platform.workflow.public import approvals_summary

    def projects(db: Session, actor: Principal) -> list[dict[str, Any]]:
        return [
            {"id": str(p.id), "code": p.code, "name": p.name} for p in project_listing(db, actor)
        ]

    register(
        "projects",
        projects,
        capability=None,
        permissions={"projects.view", "projects.view_all"},
    )
    # Scoped as the inbox is, which any signed-in person may open: no permission of its own.
    register("approvals", approvals_summary, capability=None, permissions=set())

    def public_of(module_id: str) -> Any:
        if module_id not in registry.modules:
            return None
        return import_module(f"{registry.modules[module_id].package}.public")

    requisitions = public_of("requisitions")
    if requisitions is not None:
        register(
            "requisitions",
            requisitions.listing,
            capability=requisitions.CAPABILITY,
            permissions={"requisitions.view", "requisitions.view_all"},
        )

    rfq = public_of("rfq")
    if rfq is not None:
        opens = {"rfq.view", "rfq.view_all", "rfq.create", "rfq.release"}
        register("rfqs", rfq.listing, capability=rfq.CAPABILITY, permissions=opens)

        def rfq_vendors(db: Session, actor: Principal, rfq_id: uuid.UUID) -> list[dict[str, Any]]:
            # Through `get`, which refuses an RFQ on a project this person is not on.
            return list(rfq.get(db, actor, rfq_id)["vendors"])

        register("rfq_vendors", rfq_vendors, capability=rfq.CAPABILITY, permissions=opens)

    quotations = public_of("quotations")
    if quotations is not None:
        opens = {"quotations.view", "quotations.view_all", "quotations.award"}

        def quote_counts(db: Session, actor: Principal, rfq_ids: list[uuid.UUID]) -> dict[str, int]:
            return dict(quotations.quote_counts(db, rfq_ids))

        register("quote_counts", quote_counts, capability=quotations.CAPABILITY, permissions=opens)
        register(
            "comparison",
            quotations.comparison,
            capability=quotations.CAPABILITY,
            permissions=opens,
        )

    orders = public_of("purchase_orders")
    if orders is not None:
        opens = {f"purchase_orders.{p}" for p in ("view", "view_all", "cancel", "close")}
        register("orders", orders.listing, capability=orders.CAPABILITY, permissions=opens)
        committed = committed_reader(registry)
        register("committed", committed, capability=orders.CAPABILITY, permissions=opens)

    vendors = public_of("vendors")
    if vendors is not None:

        def vendor_names(db: Session, actor: Principal) -> dict[str, str]:
            return {str(k): v.name for k, v in vendors.party_refs(db, actor.org_id).items()}

        register(
            "vendor_names",
            vendor_names,
            capability=vendors.CAPABILITY,
            permissions={"vendors.view"},
        )

    capex = public_of("capex")
    if capex is not None:

        def capex_plans(db: Session, actor: Principal) -> list[dict[str, Any]]:
            # `plans` returns the whole company's: a roll-up narrows it, so this does.
            mine = {str(p.id) for p in project_listing(db, actor)}
            return [p for p in capex.plans(db) if p["project_id"] in mine]

        register(
            "capex_plans",
            capex_plans,
            capability=capex.CAPABILITY,
            permissions={"capex.view", "capex.manage"},
        )
        register(
            "project_money",
            capex.control,
            capability=capex.CAPABILITY,
            permissions={"capex.view"},
        )

    market = public_of("market_rates")
    if market is not None:

        def market_rates(db: Session, actor: Principal) -> dict[str, Any]:
            return dict(market.overview(db))

        register(
            "market_rates",
            market_rates,
            capability=market.CAPABILITY,
            permissions={"market_rates.view"},
        )

    bulk = public_of("bulk_orders")
    if bulk is not None:
        register(
            "bulk_orders",
            bulk.utilisation,
            capability=bulk.CAPABILITY,
            permissions={"bulk_orders.view"},
        )

    payables = public_of("payables")
    if payables is not None:
        for name, read, permission in (
            ("bills", payables.pending_bills, "payables.view"),
            ("gst_vendors", payables.gst_vendors, "payables.gst.view"),
            ("hsn_codes", payables.by_code, "payables.gst.view"),
        ):
            register(name, read, capability=payables.CAPABILITY, permissions={permission})

    invoices = public_of("invoices")
    if invoices is not None:
        register(
            "invoices",
            invoices.listing,
            capability=invoices.CAPABILITY,
            permissions={"invoices.view", "invoices.verify"},
        )

    inventory = public_of("inventory")
    if inventory is not None:
        register(
            "stock",
            inventory.stock_items,
            capability=inventory.CAPABILITY,
            permissions={"inventory.view"},
        )

        register(
            "assets",
            inventory.assets,
            capability=inventory.CAPABILITY,
            permissions={"inventory.view"},
        )

    receiving = public_of("receiving")
    if receiving is not None:
        register(
            "deliveries",
            receiving.deliveries,
            capability=receiving.CAPABILITY,
            permissions={"receiving.view", "receiving.record"},
        )

    service_orders = public_of("service_orders")
    if service_orders is not None:

        def works(db: Session, actor: Principal) -> list[dict[str, Any]]:
            return list(service_orders.list_orders(db))

        register(
            "service_orders",
            works,
            capability=service_orders.CAPABILITY,
            permissions={"service_orders.view"},
        )

    negotiation = public_of("negotiation")
    if negotiation is not None:
        register(
            "negotiations",
            negotiation.listing,
            capability=negotiation.CAPABILITY,
            permissions={"negotiation.view"},
        )

    reporting = public_of("reporting")
    if reporting is not None:

        def achieved(db: Session, actor: Principal) -> dict[str, int]:
            """Project id -> saving against tender rates, where one is known."""
            ids = {p.code: str(p.id) for p in project_listing(db, actor)}
            return {
                ids[r["project"]]: r["live_paise"]
                for r in reporting.savings_by_project(db, actor)
                if r["live_paise"] is not None and r["project"] in ids
            }

        for name, read, permission in (
            ("forecast", reporting.purchase_forecast, "reporting.view"),
            ("vendor_scores", reporting.vendor_performance, "reporting.reports.view"),
            ("savings_achieved", achieved, "reporting.reports.view"),
            ("purchases", reporting.purchases, "reporting.view"),
        ):
            register(name, read, capability=reporting.CAPABILITY, permissions={permission})

    planner = public_of("planner")
    if planner is not None:

        def plan(db: Session, actor: Principal) -> list[dict[str, Any]]:
            return [
                {**item, "project_id": str(p.id)}
                for p in project_listing(db, actor)
                for item in planner.plan(db, actor, p.id)["items"]
            ]

        register("plan", plan, capability=planner.CAPABILITY, permissions={"planner.view"})

    # The small tasks, each the owning module's own function under its own permission.
    if requisitions is not None:

        def draft_requisition(db: Session, actor: Principal, asked: Any) -> dict[str, Any]:
            return dict(requisitions.create(db, actor, kind="material", **asked.model_dump()))

        register_action(
            "draft_requisition",
            draft_requisition,
            capability=requisitions.CAPABILITY,
            permissions={"requisitions.raise"},
        )
    if rfq is not None:

        def remind_vendors(db: Session, actor: Principal, asked: Any) -> dict[str, Any]:
            return dict(rfq.remind(db, actor, asked.rfq_id))

        register_action(
            "remind_vendors",
            remind_vendors,
            capability=rfq.CAPABILITY,
            permissions={"rfq.create", "rfq.release"},
        )
    if planner is not None:

        def tell_engineering(db: Session, actor: Principal, asked: Any) -> dict[str, Any]:
            return dict(planner.nudge(db, actor, asked.plan_item_id))

        register_action(
            "tell_engineering",
            tell_engineering,
            capability=planner.CAPABILITY,
            permissions={"planner.notify"},
        )


def wire_negotiation(registry: ModuleRegistry) -> None:
    """Let the comparison and the RFQ queue see a negotiation (BR-313).

    `negotiation` depends on `quotations` and `rfq`, so neither may import it back, and a
    company can have both without having bought Negotiation. Two readers, each answering
    None for a company without that licence: the rates a finalised negotiation settled,
    which refresh the comparative statement and the award, and whether an RFQ is in its
    Negotiation stage.
    """
    if "negotiation" not in registry.modules:
        return
    from app.modules.negotiation.public import CAPABILITY as NEGOTIATION
    from app.modules.negotiation.public import in_negotiation, negotiated_rates
    from app.platform.entitlements.public import is_available

    def licensed(db: Session) -> bool:
        org_id = remembered(db, ("company",), lambda: db.scalar(text("SELECT app_current_org()")))
        return org_id is not None and is_available(db, uuid.UUID(str(org_id)), NEGOTIATION)

    if "quotations" in registry.modules:
        from app.modules.quotations.public import register_negotiated

        def rates(db: Session, rfq_id: uuid.UUID) -> dict[str, Any] | None:
            return negotiated_rates(db, rfq_id) if licensed(db) else None

        register_negotiated(rates)

    if "rfq" in registry.modules:
        from app.modules.rfq.public import register_stage

        def stage(db: Session, rfq_id: uuid.UUID) -> bool | None:
            return in_negotiation(db, rfq_id) if licensed(db) else None

        register_stage(stage)


def wire_capex(registry: ModuleRegistry) -> None:
    """Put what has been committed beside the CAPEX that was approved.

    Projects & Budget and Department Views show both. The commitment is Purchase Orders'
    and Service Orders', two optional modules, and `capex` depends on nothing, so the reader
    is registered here and answers None for a company that has licensed neither - which makes
    the screen say the figure is not recorded rather than draw an empty budget bar.
    """
    if "capex" not in registry.modules:
        return
    from app.modules.capex.public import register_committed

    read = committed_reader(registry)

    def committed(db: Session, actor: Principal) -> dict[str, Any] | None:
        figures = read(db, actor)
        return None if figures is None else {r["project_id"]: r for r in figures["projects"]}

    register_committed(committed)
    _wire_project_money(registry)
    _wire_project_sites(registry)


def _wire_project_money(registry: ModuleRegistry) -> None:
    """What was asked for, ordered and received, per project and per material, for the
    budget control of Projects & Budget. Each part only where the company has the module
    and, for requisitions, the person may see them."""
    from app.modules.capex.public import register_buying
    from app.platform.entitlements.public import is_available

    def module(name: str, db: Session, actor: Principal) -> Any:
        if name not in registry.modules:
            return None
        found = import_module(f"app.modules.{name}.public")
        return found if is_available(db, actor.org_id, found.CAPABILITY) else None

    def open_requisitions(
        db: Session, actor: Principal, project_id: uuid.UUID | None
    ) -> list[dict[str, Any]] | None:
        """Asked for and not ordered yet."""
        requisitions = module("requisitions", db, actor)
        if requisitions is None or not actor.permissions & {
            "requisitions.view",
            "requisitions.view_all",
        }:
            return None
        rows = requisitions.with_stage(
            db, actor, requisitions.listing(db, actor, project_id=project_id)
        )
        return [
            r
            for r in rows
            if r["status"] in ("pending_approval", "clarification")
            or (r["status"] == "approved" and (r["stage"] or {}).get("what") in (None, *SOURCING))
        ]

    def buying(
        db: Session, actor: Principal, project_id: uuid.UUID | None
    ) -> dict[str, Any] | None:
        orders = module("purchase_orders", db, actor)
        asked = open_requisitions(db, actor, project_id)
        if orders is None and asked is None:
            return None
        bought = [] if orders is None else orders.bought(db, actor, project_id)
        received_known = orders is not None and module("receiving", db, actor) is not None
        projects: dict[str, dict[str, int]] = {}

        def add(project: str, key: str, value: int | None) -> None:
            entry = projects.setdefault(project, {})
            entry[key] = entry.get(key, 0) + (value or 0)

        for r in asked or []:
            add(r["project_id"], "asked_paise", r["estimated_value_paise"])
            if r["status"] == "approved" and (r["stage"] or {}).get("what") in SOURCING:
                add(r["project_id"], "at_rfq_paise", r["estimated_value_paise"])
        for line in bought:
            add(line["project_id"], "received_paise", line["received_paise"])
        materials = module("materials", db, actor)
        items = []
        if project_id is not None and materials is not None:
            before = materials.openings(db)
            for m in materials.project_items(db, actor, project_id):
                mine = [x for x in bought if x["project_line_id"] == m["id"]]
                earlier = before.get(m["id"], {"qty": Decimal(0), "value_paise": 0})
                wanted = (r for r in asked or [] if r["item_id"] == m["item_id"])
                items.append(
                    {
                        **m,
                        "ordered_qty": str(sum((x["quantity"] for x in mine), earlier["qty"])),
                        "committed_paise": earlier["value_paise"]
                        + sum(x["value_paise"] for x in mine),
                        "last_rate": mine[0]["rate_paise"] if mine else None,
                        "asked_qty": str(sum((Decimal(r["quantity"]) for r in wanted), Decimal(0))),
                    }
                )
        return {
            "asked_known": asked is not None,
            "received_known": received_known,
            "projects": projects,
            "items": items,
        }

    register_buying(buying)


SOURCING = ("rfq", "award")  # the steps of a requisition before anything is ordered


def _wire_project_sites(registry: ModuleRegistry) -> None:
    """Project setup makes the stores of the new project, where the company has Inventory."""
    if "inventory" not in registry.modules:
        return
    from app.core.errors import Conflict, Forbidden
    from app.modules.capex.public import register_sites
    from app.modules.inventory.public import CAPABILITY, create_store, kinds_for
    from app.platform.entitlements.public import is_available

    def sites(
        db: Session, actor: Principal, project_id: uuid.UUID, model: str, names: list[str]
    ) -> None:
        if not is_available(db, actor.org_id, CAPABILITY):
            raise Conflict("this company does not have Inventory, so a site cannot be made here")
        if "inventory.stores.manage" not in actor.permissions:
            raise Forbidden()
        for name in names:
            kind = kinds_for(model)[0]
            create_store(db, actor, project_id=project_id, name=name, kind=kind)

    register_sites(sites)


def wire_requisitions(registry: ModuleRegistry) -> None:
    """Give the requisition's stock guard something to read (BR-202, BR-203).

    Stock is Inventory & Assets', which a company buys separately, and `requisitions` must
    not require it: a customer with Material Master alone still raises requisitions. So
    the reader is registered here, and it answers None for a company that has not licensed
    Inventory & Assets - which keeps the guard silent instead of claiming an empty store.
    """
    if "requisitions" not in registry.modules or "inventory" not in registry.modules:
        return
    from app.modules.inventory.public import CAPABILITY as INVENTORY
    from app.modules.inventory.public import availability
    from app.modules.requisitions.public import OnHand, register_stock
    from app.platform.entitlements.public import is_available

    def on_hand(
        db: Session, actor: Principal, item_code: str, project_id: uuid.UUID
    ) -> OnHand | None:
        if not is_available(db, actor.org_id, INVENTORY):
            return None
        held = availability(db, item_code, project_id)
        spare = sum((qty for _, _, qty in held.elsewhere), Decimal(0))
        return OnHand(own_qty=held.own_qty, spare_elsewhere=spare, uom=held.uom)

    register_stock(on_hand)


def wire_requisition_progress(registry: ModuleRegistry) -> None:
    """Tell a requisition what became of it: its RFQ, award and order, or the call-off that
    answered it. Each of those modules is optional; the journey ends where they do."""
    if not {"requisitions", "rfq"} <= registry.modules.keys():
        return
    from app.modules.requisitions.public import register_progress
    from app.modules.rfq.public import CAPABILITY as RFQ
    from app.modules.rfq.public import made_for
    from app.platform.entitlements.public import is_available

    def steps(
        db: Session, actor: Principal, ids: list[uuid.UUID]
    ) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        if "bulk_orders" in registry.modules:
            from app.modules.bulk_orders.public import called_off

            for requisition_id, po_id in called_off(db, ids).items():
                out[str(requisition_id)] = [
                    {
                        "what": "call_off",
                        "id": str(po_id) if po_id else None,
                        "number": None,
                        "status": "ordered",
                        "due": None,
                    }
                ]
        if "service_orders" in registry.modules:
            from app.modules.service_orders.public import answered

            for key, direct in answered(db, ids).items():
                out[key] = [
                    {
                        "what": "service_order",
                        "id": str(direct["id"]),
                        "number": direct["order_no"],
                        "status": direct["status"],
                        "due": direct["end_date"],
                    }
                ]
        if not is_available(db, actor.org_id, RFQ):
            return out
        rfqs = made_for(db, ids)
        rfq_ids = [r["id"] for r in rfqs]
        awards: dict[str, str] = {}
        orders: dict[str, dict[str, Any]] = {}
        if "quotations" in registry.modules:
            from app.modules.quotations.public import award_statuses

            awards = award_statuses(db, rfq_ids)
        if "purchase_orders" in registry.modules:
            from app.modules.purchase_orders.public import made_from

            orders = {str(o["rfq_id"]): o for o in made_from(db, rfq_ids)}
        for r in rfqs:
            key = str(r["id"])
            row = out.setdefault(str(r["requisition_id"]), [])
            row.append(
                {
                    "what": "rfq",
                    "id": key,
                    "number": r["number"],
                    "status": r["status"],
                    "due": r["quotation_deadline"],
                }
            )
            if key in awards:
                row.append(
                    {
                        "what": "award",
                        "id": key,
                        "number": r["number"],
                        "status": awards[key],
                        "due": None,
                    }
                )
            if key in orders:
                order = orders[key]
                row.append(
                    {
                        "what": "order",
                        "id": str(order["id"]),
                        "number": order["number"],
                        "status": order["status"],
                        "due": order["delivery_due"],
                    }
                )
        return out

    register_progress(steps)


def wire_rfq(registry: ModuleRegistry) -> None:
    """Tell RFQ Management what the modules that depend on it know, which it may not import
    back: which RFQs have an award that still stands, so a requisition that is already bought
    is not sent out a second time (Quotations), and the vendors' performance scores for the
    suggested vendors (Analytics & Reports)."""
    if "rfq" not in registry.modules:
        return
    from app.modules.rfq import public as rfq
    from app.platform.entitlements.public import is_available

    if "quotations" in registry.modules:
        from app.modules.quotations.public import award_statuses, quoted_vendors, standing_awards

        rfq.register_awards(standing_awards)
        rfq.register_award_statuses(award_statuses)
        rfq.register_quotes(quoted_vendors)

    if "reporting" in registry.modules:
        from app.modules.reporting import public as reporting

        def scores(db: Session, actor: Principal) -> dict[str, int] | None:
            if not is_available(db, actor.org_id, reporting.CAPABILITY):
                return None
            return reporting.vendor_scores(db, actor)

        rfq.register_scores(scores)

    if "bulk_orders" in registry.modules:
        from app.modules.bulk_orders import public as bulk

        def desk(db: Session, actor: Principal, fields: dict[str, Any]) -> dict[str, Any] | None:
            if not is_available(db, actor.org_id, bulk.CAPABILITY):
                return None
            return bulk.prepare(db, actor, fields)

        rfq.register_bulk_desk(desk)

    def otherwise_bought(db: Session, ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """Requisitions answered without an RFQ: a call-off, or a direct service order."""
        found: set[uuid.UUID] = set()
        if "bulk_orders" in registry.modules:
            from app.modules.bulk_orders.public import called_off

            found |= set(called_off(db, ids))
        if "service_orders" in registry.modules:
            from app.modules.service_orders.public import answered

            found |= {uuid.UUID(key) for key in answered(db, ids)}
        return found

    rfq.register_call_offs(otherwise_bought)


def wire_service_orders(registry: ModuleRegistry) -> None:
    """Let a direct service order answer an approved service requisition that no vendor has
    been asked about."""
    if not {"service_orders", "requisitions"} <= registry.modules.keys():
        return
    from app.core.errors import Conflict
    from app.modules.requisitions import public as requisitions
    from app.modules.service_orders.public import register_requisitions
    from app.platform.entitlements.public import is_available

    def read(db: Session, actor: Principal, requisition_id: uuid.UUID) -> dict[str, Any] | None:
        if not is_available(db, actor.org_id, requisitions.CAPABILITY):
            return None
        found = requisitions.get(db, actor, requisition_id)
        if found["kind"] != "service":
            raise Conflict("only a service requisition can become a service order")
        if found["status"] != "approved":
            raise Conflict("the requisition must be approved first")
        if any(s["what"] == "rfq" and s["status"] != "cancelled" for s in found["steps"]):
            raise Conflict("vendors have already been asked to quote for this requisition")
        return found

    register_requisitions(read)


def wire_purchase_orders(registry: ModuleRegistry) -> None:
    """Tell Purchase Orders what has actually arrived, and give it Service Orders' and
    Bulk Orders' desks.

    An approved award for work ends in a service order (founder, screen 12). Service Orders
    is bought separately, so the desk answers None for a company without it, and Purchase
    Orders then tells the buyer that no order could be issued.

    `receiving` already depends on `purchase_orders`, so the order module may not import
    it back, and a company can have orders without having bought Receive Material. The
    reader is registered here and answers None for a company without that licence, which
    is what makes the order screen say the *received* column is not available instead of
    showing a zero against an order nobody is recording receipts for.
    """
    if "purchase_orders" not in registry.modules:
        return
    from app.modules.purchase_orders.public import (
        register_arrivals,
        register_bulk_desk,
        register_receipts,
        register_service_desk,
    )
    from app.platform.entitlements.public import is_available

    if "bulk_orders" in registry.modules:
        from app.modules.bulk_orders import public as bulk

        def bulk_desk(
            db: Session, org_id: uuid.UUID, award: dict[str, Any]
        ) -> dict[str, Any] | None:
            if not is_available(db, org_id, bulk.CAPABILITY):
                return None
            return bulk.create_from_award(db, org_id, award)

        register_bulk_desk(bulk_desk)

    if "service_orders" in registry.modules:
        from app.modules.service_orders.public import CAPABILITY as SERVICE_ORDERS
        from app.modules.service_orders.public import create_from_award

        def desk(db: Session, org_id: uuid.UUID, award: dict[str, Any]) -> dict[str, Any] | None:
            if not is_available(db, org_id, SERVICE_ORDERS):
                return None
            return create_from_award(db, org_id, award)

        register_service_desk(desk)

    if "receiving" not in registry.modules:
        return
    from app.modules.receiving.public import CAPABILITY as RECEIVING
    from app.modules.receiving.public import goods_arrived, received_by_order

    def arrivals(db: Session, org_id: uuid.UUID, po_id: uuid.UUID) -> bool:
        # Whatever the licence says today: goods recorded earlier still arrived.
        return goods_arrived(db, po_id)

    register_arrivals(arrivals)

    def receipts(
        db: Session, actor: Principal, po_ids: list[str] | None = None
    ) -> dict[str, Any] | None:
        if not is_available(db, actor.org_id, RECEIVING):
            return None
        return received_by_order(db, po_ids)

    register_receipts(receipts)


def wire_receiving(registry: ModuleRegistry) -> None:
    """Join Receive Material to Service Orders (Service GRN) and to Bills & Payables (the
    bill of a site purchase goes to Accounts).

    All three are optional modules and Receive Material must not require the other two, so
    none may import another; the composition root joins them through Receive Material's
    ports. Each answer checks the asking company's licence: a company without Service
    Orders sees the Service GRN tab as not available, and one without Bills & Payables
    cannot send a site purchase's bill (it is refused, not lost).
    """
    if "receiving" not in registry.modules:
        return
    from app.modules.receiving.ports import register_bill_desk, register_service_orders
    from app.platform.entitlements.public import is_available

    if "service_orders" in registry.modules:
        from app.modules.service_orders.public import CAPABILITY as SERVICE_ORDERS
        from app.modules.service_orders.public import orders_for_receipt

        def orders(db: Session, org_id: uuid.UUID) -> list[dict[str, Any]] | None:
            if not is_available(db, org_id, SERVICE_ORDERS):
                return None
            return orders_for_receipt(db)

        register_service_orders(orders)

    if "payables" in registry.modules:
        from app.modules.payables.public import CAPABILITY as PAYABLES
        from app.modules.payables.public import add_site_purchase_bill

        def desk(db: Session, actor: Principal, **bill: Any) -> dict[str, Any] | None:
            if not is_available(db, actor.org_id, PAYABLES):
                return None
            return add_site_purchase_bill(db, actor, **bill)

        register_bill_desk(desk)


def build_registry(extra_packages: Sequence[str] = ()) -> ModuleRegistry:
    return ModuleRegistry.from_packages([*PLATFORM_PACKAGES, *OPTIONAL_PACKAGES, *extra_packages])


def wire_purchase_rules(registry: ModuleRegistry) -> None:
    """Check an award against what the company has agreed in Our Rules."""
    if not {"costing", "quotations"} <= set(registry.modules):
        return
    from app.modules.costing.public import RULES, check_purchase
    from app.modules.quotations.public import register_purchase_checks
    from app.platform.entitlements.public import is_available

    def checks(
        db: Session, actor: Principal, *, rfq: dict[str, Any], vendor: str, rate_paise: int
    ) -> dict[str, list[str]]:
        if not is_available(db, actor.org_id, RULES):
            return {"breaks": [], "notes": []}
        return check_purchase(
            db,
            description=str(rfq["description"]),
            unit=str(rfq["uom"]),
            rate_paise=rate_paise,
            vendor_name=vendor,
        )

    register_purchase_checks(checks)


def wire_client_billing(registry: ModuleRegistry) -> None:
    """Show what has been ordered beside the work done. None without an orders module."""
    if "client_billing" not in registry.modules:
        return
    from app.modules.client_billing.public import register_ordered

    read = committed_reader(registry)

    def ordered(db: Session, actor: Principal, project_id: uuid.UUID) -> int | None:
        figures = read(db, actor, project_id=project_id)
        if figures is None:
            return None
        return sum(int(r["committed_paise"]) for r in figures["projects"])

    register_ordered(ordered)


def wire_reconciliation(registry: ModuleRegistry) -> None:
    """What was ordered and received of each material of a BOQ, by its item code. Each only
    where the company has the module that knows it."""
    if "reconciliation" not in registry.modules:
        return
    from app.modules.reconciliation.public import Bought, register_bought
    from app.platform.entitlements.public import is_available

    def module(name: str, db: Session, actor: Principal) -> Any:
        if name not in registry.modules:
            return None
        found = import_module(f"app.modules.{name}.public")
        return found if is_available(db, actor.org_id, found.CAPABILITY) else None

    def bought(db: Session, actor: Principal, project_id: uuid.UUID) -> Bought:
        orders = module("purchase_orders", db, actor)
        materials = module("materials", db, actor)
        if orders is None or materials is None:
            return Bought()
        before = materials.openings(db)
        ordered: dict[str, Decimal] = {}
        received: dict[str, Decimal] = {}
        codes = {}
        for m in materials.project_items(db, actor, project_id):
            codes[m["id"]] = code = m["item_code"]
            earlier = before.get(m["id"], {"qty": Decimal(0)})["qty"]
            ordered[code] = ordered.get(code, Decimal(0)) + earlier
        for line in orders.bought(db, actor, project_id):
            code = codes.get(line["project_line_id"])
            if code is not None:
                ordered[code] += line["quantity"]
                received[code] = received.get(code, Decimal(0)) + (line["received"] or 0)
        known = module("receiving", db, actor) is not None
        return Bought(ordered, received if known else None)

    register_bought(bought)


def wire_schedule(registry: ModuleRegistry) -> None:
    """Give the schedule a project's items when it has no BOQ, and the procurement plan the
    dates of a frozen schedule. Each only where the company has the other module."""
    if "schedule" not in registry.modules:
        return
    from app.modules.schedule.public import register_buying_dates, register_items
    from app.platform.entitlements.public import is_available

    def items(db: Session, actor: Principal, project_id: uuid.UUID) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for module, code, words, unit in (
            ("materials", "item_code", "description", "uom"),
            ("services", "service_code", "title", "unit"),
        ):
            if module not in registry.modules:
                continue
            master = import_module(f"app.modules.{module}.public")
            if not is_available(db, actor.org_id, master.CAPABILITY):
                continue
            out += [
                {
                    "id": line["id"],
                    "code": line[code],
                    "description": line[words],
                    "unit": line[unit],
                    "quantity": line["approved_qty"],
                    "rate_paise": line["capex_rate_paise"],
                    "service": module == "services",
                }
                for line in master.project_items(db, actor, project_id)
                if line["approved_qty"] and float(line["approved_qty"]) > 0
            ]
        return out

    register_items(items)

    if "planner" in registry.modules:
        from app.modules.planner.public import CAPABILITY as PLANNER
        from app.modules.planner.public import set_dates

        def dates(
            db: Session, actor: Principal, project_id: uuid.UUID, rows: list[dict[str, Any]]
        ) -> int | None:
            if not is_available(db, actor.org_id, PLANNER):
                return None
            return set_dates(db, actor, project_id, rows)

        register_buying_dates(dates)


def wire_modules(registry: ModuleRegistry) -> None:
    """Join the installed modules through their ports. Every process that runs module code
    needs this, not only the API: a timed job run by the scheduler without it would find
    its ports empty and quietly do nothing."""
    wire_project_directory(registry)
    wire_project_stores(registry)
    wire_reference_rates(registry)
    wire_negotiation_alerts(registry)
    wire_vendor_expiry_reminders(registry)
    wire_analytics(registry)
    wire_planner(registry)
    wire_assistant(registry)
    wire_negotiation(registry)
    wire_capex(registry)
    wire_requisitions(registry)
    wire_requisition_progress(registry)
    wire_rfq(registry)
    wire_service_orders(registry)
    wire_purchase_orders(registry)
    wire_receiving(registry)
    wire_reports(registry)
    wire_market_rates(registry)
    wire_vendor_portal(registry)
    wire_bulk_orders(registry)
    wire_purchase_rules(registry)
    wire_client_billing(registry)
    wire_reconciliation(registry)
    wire_schedule(registry)


def create_app(
    *,
    extra_packages: Sequence[str] = (),
    authenticator: Authenticator | None = None,
    messaging: Messaging | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    validate_for_environment(settings)  # refuses dev secrets / simulated providers in prod
    registry = build_registry(extra_packages)
    set_registry(registry)
    wire_modules(registry)

    app = FastAPI(title=settings.product_name, version="0.1.0")
    app.state.registry = registry
    if authenticator is None:
        from app.platform.access.public import resolve_for_session
        from app.platform.identity.public import SessionAuthenticator

        authenticator = SessionAuthenticator(permissions=resolve_for_session)
    app.state.authenticator = authenticator
    app.state.messaging = messaging or build_messaging(
        settings.email_provider, settings.sms_provider
    )

    for module in registry.modules.values():
        if module.router is not None:
            app.include_router(module.router, prefix=API_PREFIX)

    # Fail start-up if any route guard names a capability no installed module declares.
    from app.platform.entitlements.public import validate_declared

    validate_declared()

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(f"{API_PREFIX}/demo/logins", include_in_schema=False)
    def demo_logins() -> dict[str, list[dict[str, Any]]]:
        """The invented company's logins, on a demonstration only. Elsewhere: none."""
        from app.demo.people import logins

        return {"logins": logins() if settings.demo else []}

    return app
