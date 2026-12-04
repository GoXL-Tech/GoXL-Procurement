"""Public interface of Service Master (every module may use it).

    CAPABILITY                              the licence this module needs

    register_project_directory(check)       the projects module offers a project check
    unregister_project_directory()
    project_directory_available()           is a check available right now?

Reads for other modules (own company only, under the caller's row-level security):

    get_item(db, item_id)                   one service
    project_items(db, actor, project_id)    the services on a project, with their rates
    project_line_id(db, project_id, item_id)  the id of one service's line on a project

For the Service Orders module, when it is built (nothing uses these yet):

    record_awarded_quantity(...)            report an award or a cancellation, once per
                                            source event; returns False if already counted
    awarded_quantities(db, project_line_id) awarded, cancelled and net awarded
    quantity_movements(db, project_line_id) the movements behind those totals

Service Master is a module of its own: a customer may license services without materials,
so this module never depends on `materials`, and the project directory port is its own.
"""

from __future__ import annotations

from app.modules.services.directory import (
    ProjectDirectory,
    project_directory_available,
    register_project_directory,
    unregister_project_directory,
)
from app.modules.services.ledger import InvalidMovement
from app.modules.services.ledger import movements as quantity_movements
from app.modules.services.ledger import quantities as awarded_quantities
from app.modules.services.ledger import record_quantity as record_awarded_quantity
from app.modules.services.service import find_line_id as project_line_id
from app.modules.services.service import get_item
from app.modules.services.service import list_project_lines as project_items

CAPABILITY = "services.catalogue"

__all__ = [
    "CAPABILITY",
    "InvalidMovement",
    "ProjectDirectory",
    "awarded_quantities",
    "get_item",
    "project_directory_available",
    "project_items",
    "project_line_id",
    "quantity_movements",
    "record_awarded_quantity",
    "register_project_directory",
    "unregister_project_directory",
]
