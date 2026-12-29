"""Operational commands. Run with the *owner* database role.

python -m app.cli sync-registry          # upsert module/capability catalogue
python -m app.cli bootstrap-platform NAME # create the provider (platform) organisation
python -m app.cli relay [BATCH]          # deliver outbox events to their consumers once
python -m app.cli fetch-market-rates     # download and load the official price index now
python -m app.cli run-scheduler [--loop] # run the timed jobs that are due (cron: every 5 min)
python -m app.cli run-scheduler --job N  # run one timed job now, due or not
python -m app.cli scheduler-status       # each timed job, its schedule and its last run
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Sequence

from sqlalchemy import text

from app.core.db import owner_engine
from app.core.modules import ModuleRegistry
from app.core.registry_state import set_registry
from app.main import build_registry, wire_modules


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


def create_platform_admin(full_name: str, email: str) -> str:
    """Create a Platform Administrator in the platform organisation. Returns a one-time
    set-password link. Platform administrators are created only by this operational
    command, never through the API."""
    from app.core.config import get_settings
    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.platform.audit.public import record
    from app.platform.identity.public import create_invited_user, issue_password_setup

    settings = get_settings()
    with owner_engine().connect() as conn:
        org_id = conn.scalar(text("SELECT id FROM organisations WHERE kind = 'platform'"))
    if org_id is None:
        raise SystemExit("run bootstrap-platform first")
    with tenant_session(org_id=org_id, org_kind=OrgKind.PLATFORM, engine=owner_engine()) as db:
        user_id = create_invited_user(db, org_id=org_id, full_name=full_name, email=email)
        db.execute(
            text(
                "INSERT INTO user_roles (org_id, user_id, role_code)"
                " VALUES (:o, :u, 'platform_administrator')"
            ),
            {"o": org_id, "u": user_id},
        )
        record(
            db,
            org_id=org_id,
            action="access.platform_admin_created",
            subject_type="user",
            subject_id=str(user_id),
            data={"via": "cli"},
        )
        token = issue_password_setup(
            db, user_id=user_id, org_id=org_id, ttl_minutes=settings.password_reset_ttl_minutes
        )
    return f"{settings.public_base_url}/reset-password#token={token}"


def grant_recovery_authority(email: str) -> None:
    """Grant access.recover_super_admin to an existing Platform Administrator. Never a role
    default: each recovery officer is named explicitly, and the grant is audited."""
    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.platform.audit.public import record

    with owner_engine().connect() as conn:
        row = conn.execute(
            text(
                "SELECT u.id, u.org_id FROM users u JOIN organisations o ON o.id = u.org_id"
                " JOIN user_roles r ON r.user_id = u.id AND r.role_code = 'platform_administrator'"
                " WHERE o.kind = 'platform' AND lower(u.email) = lower(:e)"
            ),
            {"e": email},
        ).first()
    if row is None:
        raise SystemExit("no Platform Administrator with that email")
    with tenant_session(org_id=row.org_id, org_kind=OrgKind.PLATFORM, engine=owner_engine()) as db:
        db.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id, effect)"
                " VALUES (:o, :u, 'access.recover_super_admin', 'grant')"
                " ON CONFLICT (org_id, user_id, permission_id) DO UPDATE SET effect = 'grant'"
            ),
            {"o": row.org_id, "u": row.id},
        )
        record(
            db,
            org_id=row.org_id,
            action="access.recovery_authority_granted",
            subject_type="user",
            subject_id=str(row.id),
            data={"via": "cli"},
        )


def fetch_market_rates() -> int:
    """The monthly download of the official price index (Market Rate Intelligence). Run by
    the server's scheduler once a month; prints one line of JSON, exits 1 on failure."""
    import json

    from app.core.db import tenant_session
    from app.core.principal import OrgKind
    from app.modules.market_rates.fetch import FetchError, fetch_and_load

    with owner_engine().connect() as conn:
        org_id = conn.scalar(text("SELECT id FROM organisations WHERE kind = 'platform'"))
    if org_id is None:
        print(json.dumps({"status": "failed", "reason": "run bootstrap-platform first"}))
        return 1
    try:
        with tenant_session(org_id=org_id, org_kind=OrgKind.PLATFORM) as db:
            result = fetch_and_load(db, org_id=uuid.UUID(str(org_id)))
    except FetchError as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}))
        return 1
    print(json.dumps(result, default=str))
    return 0


def run_scheduler(argv: Sequence[str]) -> int:
    """Run what is due once, or keep checking every minute with --loop. Exits 1 when a job
    failed on a single run, so a cron wrapper can alert on it, and 2 on a wrong command.
    With --loop an error (the database restarting, say) is printed and the next check
    tries again: the worker never stops by itself."""
    import json
    import time

    from app.platform.jobs.public import run_due, scheduled

    registry = build_registry()  # modules schedule their jobs as they are imported
    set_registry(registry)
    wire_modules(registry)  # the jobs read other modules through these ports
    loop = "--loop" in argv
    only = None
    if "--job" in argv:
        names = [s["name"] for s in scheduled()]
        only = next(iter(argv[argv.index("--job") + 1 :]), None)
        if only not in names:
            print(f"--job needs one of: {', '.join(names)}", file=sys.stderr)
            return 2
        if loop:
            print("--job runs one job once; leave out --loop", file=sys.stderr)
            return 2
    while True:
        try:
            report = run_due(only=only)
        except Exception as exc:
            if not loop:
                raise
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}"[:500]}), flush=True)
            time.sleep(60)
            continue
        print(
            json.dumps(
                {
                    "ran": report.ran,
                    "failed": report.failed,
                    "busy": report.busy,
                    "details": report.details,
                },
                default=str,
            ),
            flush=True,
        )
        if not loop:
            return 1 if report.failed else 0
        time.sleep(60)


def scheduler_status() -> int:
    import json

    from app.platform.jobs.public import status

    set_registry(build_registry())
    print(json.dumps(status(), indent=2, default=str))
    return 0


def main(argv: Sequence[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "sync-registry":
        sync_registry(build_registry())
        print("registry synchronised")
        return 0
    if argv[0] == "create-platform-admin" and len(argv) == 3:
        print("One-time set-password link (expires soon, share securely):")
        print(create_platform_admin(argv[1], argv[2]))
        return 0
    if argv[0] == "grant-recovery-authority" and len(argv) == 2:
        grant_recovery_authority(argv[1])
        print("recovery authority granted")
        return 0
    if argv[0] == "bootstrap-platform" and len(argv) == 2:
        print(bootstrap_platform(argv[1]))
        return 0
    if argv[0] == "run-scheduler":
        return run_scheduler(argv[1:])
    if argv[0] == "scheduler-status" and len(argv) == 1:
        return scheduler_status()
    if argv[0] == "fetch-market-rates" and len(argv) == 1:
        set_registry(build_registry())
        return fetch_market_rates()
    if argv[0] == "relay" and len(argv) in (1, 2):
        from app.platform.relay.public import DEFAULT_BATCH, run_once

        registry = build_registry()  # handlers register as their modules are imported
        set_registry(registry)
        wire_modules(registry)  # the handlers read other modules through these ports
        report = run_once(limit=int(argv[1]) if len(argv) == 2 else DEFAULT_BATCH)
        print(
            f"read {report.read}, delivered {report.delivered}, skipped {report.skipped},"
            f" failed {report.failed}, gave up {report.dead_lettered},"
            f" published {report.published}"
        )
        for line in report.errors:
            print(f"  {line}", file=sys.stderr)
        return 1 if report.dead_lettered else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
