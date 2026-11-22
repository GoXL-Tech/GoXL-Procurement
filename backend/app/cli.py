"""Operational commands. Run with the *owner* database role.

python -m app.cli sync-registry          # upsert module/capability catalogue
python -m app.cli bootstrap-platform NAME # create the provider (platform) organisation
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Sequence

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.modules import ModuleRegistry
from app.main import build_registry


def sync_registry(registry: ModuleRegistry) -> None:
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE registry_capabilities SET installed = false"))
        conn.execute(text("UPDATE registry_modules SET installed = false"))
        for m in registry.modules.values():
            conn.execute(
                text(
                    "INSERT INTO registry_modules (id, name, kind, version, installed)"
                    " VALUES (:id, :name, :kind, :version, true)"
                    " ON CONFLICT (id) DO UPDATE SET name = excluded.name, kind = excluded.kind,"
                    " version = excluded.version, installed = true"
                ),
                {
                    "id": m.manifest.id,
                    "name": m.manifest.name,
                    "kind": m.manifest.kind.value,
                    "version": m.manifest.version,
                },
            )
            for cap in m.manifest.capabilities:
                conn.execute(
                    text(
                        "INSERT INTO registry_capabilities (id, module_id, name, installed)"
                        " VALUES (:id, :module, :name, true)"
                        " ON CONFLICT (id) DO UPDATE SET module_id = excluded.module_id,"
                        " name = excluded.name, installed = true"
                    ),
                    {"id": cap.id, "module": m.manifest.id, "name": cap.name},
                )


def bootstrap_platform(name: str) -> uuid.UUID:
    org_id = uuid.uuid4()
    with owner_engine().begin() as conn:
        existing = conn.scalar(text("SELECT id FROM organisations WHERE kind = 'platform'"))
        if existing:
            return uuid.UUID(str(existing))
        conn.execute(
            text(
                "INSERT INTO organisations (id, kind, name, status)"
                " VALUES (:id, 'platform', :name, 'active')"
            ),
            {"id": org_id, "name": name},
        )
    return org_id


def main(argv: Sequence[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "sync-registry":
        sync_registry(build_registry())
        print("registry synchronised")
        return 0
    if argv[0] == "bootstrap-platform" and len(argv) == 2:
        print(bootstrap_platform(argv[1]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
