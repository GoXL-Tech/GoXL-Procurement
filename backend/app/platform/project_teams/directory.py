"""The store directory port: how this screen learns a project's sites and stores.

Screen 8 lists a project's sites and stores beside its team (JM p.17-18). Those belong to
**Aarya's `inventory` module** (`inventory_stores`, ownership question O-6, answered 5 Dec
2026), which also owns adding them and naming their manager and in-charge. This module
reads them and writes nothing.

It cannot import `inventory` directly: `inventory` is an optional module and this screen is
platform, and the module boundary (ADR-0010, rule 2) forbids a platform module from
reaching into an optional one. A platform module must also not be made to depend on a
licence somebody may not hold. So the composition root registers one function at start-up,
exactly as it already does for the project directory of the two Masters:

    register_store_directory(lambda db, org_id, project_id: ...)   # rows, or None

The answer is read inside the caller's own transaction and under the caller's row-level
security, so it can only ever name stores of the caller's own company.

**Two cases are not failures**, because the team panel must still work without Inventory:

* nobody registered a directory - the suite runs without the Inventory module at all;
* the directory answers `None` - the module is installed but this company is not licensed
  for it, or has switched it off.

Both come back from `stores_of_project` as `None`, and the screen then reports
`stores_available: false` with an empty list, rather than refusing the whole panel or
pretending the project has no stores.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

# db, org_id, project_id -> that project's stores, or None when the company has no
# Inventory licence. Each row: id, name, kind, active.
StoreDirectory = Callable[[Session, uuid.UUID, uuid.UUID], list[dict[str, Any]] | None]

_directory: StoreDirectory | None = None


def register_store_directory(read: StoreDirectory) -> None:
    global _directory
    _directory = read


def unregister_store_directory() -> None:
    global _directory
    _directory = None


def store_directory_available() -> bool:
    """Is anybody answering for sites and stores in this deployment?"""
    return _directory is not None


def stores_of_project(
    db: Session, org_id: uuid.UUID, project_id: uuid.UUID
) -> list[dict[str, Any]] | None:
    """The project's sites and stores, or None when they cannot be read for this company."""
    if _directory is None:
        return None
    return _directory(db, org_id, project_id)
