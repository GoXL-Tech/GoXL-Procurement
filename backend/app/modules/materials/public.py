"""Public interface of Material Master.

    CAPABILITY                              the licence this module needs
    register_project_directory(check)       the projects module offers a project check
    unregister_project_directory()
    project_directory_available()           is a check available right now?

**Why a project directory port.** A material's rates and approved quantity belong to one
project, but the `projects` module is not built yet. This module will not invent a project
lookup and will not store a project id nobody has checked: until a directory is registered,
every project endpoint answers 503 and explains why. When the projects module exists, it
registers one function at start-up and nothing here has to change:

    register_project_directory(lambda db, org_id, project_id: ...)   # True if it exists

The check is asked inside the caller's own transaction and under the caller's row-level
security, so it can only confirm a project of the caller's own company.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

CAPABILITY = "materials.catalogue"

# db, org_id, project_id -> True when that project exists in that company.
ProjectDirectory = Callable[[Session, uuid.UUID, uuid.UUID], bool]

_directory: ProjectDirectory | None = None

__all__ = [
    "CAPABILITY",
    "ProjectDirectory",
    "project_directory_available",
    "register_project_directory",
    "unregister_project_directory",
]


def register_project_directory(check: ProjectDirectory) -> None:
    global _directory
    _directory = check


def unregister_project_directory() -> None:
    global _directory
    _directory = None


def project_directory_available() -> bool:
    return _directory is not None


def _check_project(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    """Internal: ask the registered directory. Raises if none is registered."""
    if _directory is None:
        raise LookupError("no project directory is registered")
    return _directory(db, org_id, project_id)
