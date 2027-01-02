"""Public interface of Material Master (every module may use it).

    CAPABILITY                              the licence this module needs
    PRICE_HISTORY                           the separate licence for purchase prices

    register_project_directory(check)       the projects module offers a project check
    unregister_project_directory()
    project_directory_available()           is a check available right now?

Reads for other modules (own company only, under the caller's row-level security):

    get_item(db, item_id)                   one material
    item_briefs(db)                         code, HSN and category of every material, by id
    openings(db)                            what each line had ordered before this system
    project_items(db, actor, project_id)    the materials on a project, with their rates
    quantities(db, project_line_id)         ordered, received, cancelled, awaiting delivery
    approved_left(db, project_line_id)      approved quantity not ordered yet; None: no limit
    price_history(db, item_id)              what the material has cost

Doors for the modules that report what happened (Purchase Orders: ordered, cancelled and
the rate; Receive Material: received):

    record_quantity(db, *, org_id, project_line_id, kind, qty, source_module,
                    source_event_id)        -> True when stored, False when already counted
    record_price(db, *, org_id, item_id, unit_rate_paise, source_module, source_event_id,
                 project_id=None, po_ref=None)

Both are counted once per `source_event_id`, so the same event reported twice changes
nothing, and both are written in the caller's own transaction. The project directory port is
described in `directory.py`.
"""

from __future__ import annotations

from app.modules.materials.directory import (
    ProjectDirectory,
    project_directory_available,
    register_project_directory,
    unregister_project_directory,
)
from app.modules.materials.ledger import (
    approved_left,
    price_history,
    quantities,
    record_price,
    record_quantity,
)
from app.modules.materials.opening import openings
from app.modules.materials.service import get_item, item_briefs
from app.modules.materials.service import list_project_lines as project_items

CAPABILITY = "materials.catalogue"
PRICE_HISTORY = "materials.price_history"

__all__ = [
    "CAPABILITY",
    "PRICE_HISTORY",
    "ProjectDirectory",
    "approved_left",
    "get_item",
    "item_briefs",
    "openings",
    "price_history",
    "project_directory_available",
    "project_items",
    "quantities",
    "record_price",
    "record_quantity",
    "register_project_directory",
    "unregister_project_directory",
]
