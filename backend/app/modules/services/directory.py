"""The project directory port: how this module checks that a project exists.

A service's rates and approved quantity belong to one project, but the `projects` module is
not built yet. This module will not invent a project lookup and will not store a project id
nobody has checked, so it asks whoever owns projects instead.

Until a directory is registered, every project endpoint refuses the work. When the projects
module exists it registers one function at start-up and nothing else here changes:

    register_project_directory(lambda db, org_id, project_id: ...)   # True if it exists

The check is asked inside the caller's own transaction and under the caller's row-level
security, so it can only ever confirm a project of the caller's own company.

Service Master keeps its own port: a customer may license services without materials, so
neither module may depend on the other.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

# db, org_id, project_id -> True when that project exists in that company.
ProjectDirectory = Callable[[Session, uuid.UUID, uuid.UUID], bool]

_directory: ProjectDirectory | None = None


def register_project_directory(check: ProjectDirectory) -> None:
    global _directory
    _directory = check


def unregister_project_directory() -> None:
    global _directory
    _directory = None


def project_directory_available() -> bool:
    return _directory is not None


def check_project(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    """Ask the registered directory. Raises if none is registered."""
    if _directory is None:
        raise LookupError("no project directory is registered")
    return _directory(db, org_id, project_id)
