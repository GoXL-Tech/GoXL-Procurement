"""Public interface of Service Master (every module may use it).

    CAPABILITY                              the licence this module needs

    register_project_directory(check)       the projects module offers a project check
    unregister_project_directory()
    project_directory_available()           is a check available right now?

Reads for other modules (own company only, under the caller's row-level security):

    get_item(db, item_id)                   one service
    project_items(db, actor, project_id)    the services on a project, with their rates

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
from app.modules.services.service import get_item
from app.modules.services.service import list_project_lines as project_items

CAPABILITY = "services.catalogue"

__all__ = [
    "CAPABILITY",
    "ProjectDirectory",
    "get_item",
    "project_directory_available",
    "project_items",
    "register_project_directory",
    "unregister_project_directory",
]
