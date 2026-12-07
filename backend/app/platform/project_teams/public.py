"""Public interface of the Project Teams screen.

    register_store_directory(read)      the Inventory module offers a store list
    unregister_store_directory()
    store_directory_available()         is a store list available in this deployment?

Only the composition root calls these; the port itself is described in `directory.py`.
This screen reads and publishes nothing else: a project's team is read and written through
`projects.public`, and its sites and stores belong to `inventory`.
"""

from __future__ import annotations

from app.platform.project_teams.directory import (
    StoreDirectory,
    register_store_directory,
    store_directory_available,
    unregister_store_directory,
)

__all__ = [
    "StoreDirectory",
    "register_store_directory",
    "store_directory_available",
    "unregister_store_directory",
]
