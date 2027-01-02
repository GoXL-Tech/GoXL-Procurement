"""Public interface of Inventory & Assets (every module may use it).

    CAPABILITY                          the licence this module needs
    stores_of(db, project_id)           the stores and sites of a project (Project Teams,
                                        Requisitions, Receive Material pickers)
    availability(db, item_code, project_id)
                                        on hand in the project and spare elsewhere (the
                                        requisition stock guard, BR-202 / BR-203)
    list_stores(db, principal, ...)     the stores this person may see, with who runs each
    stock_overview(db, principal)       the Overview tab: stock and asset totals (same check)
    stock_items(db, principal, ...)     stock lines of the stores this person may see (the
                                        caller has checked `inventory.view`)
    assets(db, principal, ...)          the asset register with book values (same check)
    receive(db, *, org_id, store_id, item_code, description, uom, qty, rate_paise,
            source_module, source_event_id, ...)
                                        stock in from a goods receipt or site purchase, once
                                        per event (BR-405); False when already counted
    visible_store_ids(db, principal)    the stores this person may act for (None: every
                                        store); store roles only their own (BR-404)
    store_limited(db, principal)        is this person limited to their own stores?
    create_store(db, actor, ...)        a store or site of a project (the caller has checked
                                        `inventory.stores.manage`); kinds_for(model) its kinds
    register_demand_source(fn)          where the over-procurement check reads open
                                        requisitions (Receive Material registers it)
    register_site_guard(fn)             BR-007: who may refuse switching a site off
                                        (Bulk Orders registers it)

All run in the caller's transaction and tenant context.
"""

from __future__ import annotations

from app.modules.inventory.access import store_limited, visible_store_ids
from app.modules.inventory.api import CAPABILITY
from app.modules.inventory.assets import list_assets as assets
from app.modules.inventory.demand import DemandSource, register_demand_source
from app.modules.inventory.overview import summary as stock_overview
from app.modules.inventory.ports import Availability, StoreInfo, availability, stores_of
from app.modules.inventory.stock import list_items as stock_items
from app.modules.inventory.stock import receive
from app.modules.inventory.stores import (
    SiteGuard,
    create_store,
    kinds_for,
    list_stores,
    register_site_guard,
)

__all__ = [
    "CAPABILITY",
    "Availability",
    "DemandSource",
    "SiteGuard",
    "StoreInfo",
    "assets",
    "availability",
    "create_store",
    "kinds_for",
    "list_stores",
    "receive",
    "register_demand_source",
    "register_site_guard",
    "stock_items",
    "stock_overview",
    "store_limited",
    "stores_of",
    "visible_store_ids",
]
