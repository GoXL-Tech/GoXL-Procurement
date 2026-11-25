"""Test harness. Requires a PostgreSQL with the goxl_owner / goxl_app roles
(scripts/local-postgres.sh or the CI service). Uses database `goxl_test`, rebuilt from
migrations once per session. Tests isolate themselves with fresh organisations rather than
truncation (audit_events is append-only by design).
"""

from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

TEST_DB = os.environ.get("GOXL_TEST_DB", "goxl_test")
HOST = os.environ.get("GOXL_TEST_DB_HOST", "localhost:5433")
os.environ["GOXL_ENVIRONMENT"] = "test"
# Uploaded files go to a throwaway folder, never into the source tree.
os.environ.setdefault("GOXL_STORAGE_LOCAL_DIR", tempfile.mkdtemp(prefix="goxl-storage-"))
os.environ["GOXL_DATABASE_URL"] = f"postgresql+psycopg://goxl_app:goxl_app_dev@{HOST}/{TEST_DB}"
os.environ["GOXL_DATABASE_OWNER_URL"] = (
    f"postgresql+psycopg://goxl_owner:goxl_owner_dev@{HOST}/{TEST_DB}"
)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.cli import sync_registry  # noqa: E402
from app.core.db import owner_engine  # noqa: E402
from app.core.principal import OrgKind, Principal  # noqa: E402
from app.core.sql import TENANT, enable_rls, grant_app  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.fixtures import refmod  # noqa: E402

EXTRA = ("tests.fixtures.refmod", "tests.fixtures.refdep")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rebuild_database() -> None:
    with owner_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.execute(text("REVOKE ALL ON SCHEMA public FROM PUBLIC"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO goxl_app"))
    cfg = Config(os.path.join(BACKEND, "alembic.ini"))
    command.upgrade(cfg, "heads")
    with owner_engine().begin() as conn:
        conn.execute(text(refmod.TABLE_SQL))
        conn.execute(text(enable_rls("ref_items", {"ref_items_tenant": ("ALL", TENANT)})))
        conn.execute(text(grant_app("ref_items", ["SELECT", "INSERT", "UPDATE", "DELETE"])))


class TokenAuthenticator:
    """Test-only authenticator: 'Authorization: Bearer <token>' -> registered Principal.

    Lives under tests/ and is never importable by the application.
    """

    def __init__(self) -> None:
        self.tokens: dict[str, Principal] = {}

    def authenticate(self, request: Request) -> Principal | None:
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            return None
        return self.tokens.get(header.removeprefix("Bearer "))


@dataclass
class Org:
    id: uuid.UUID
    kind: OrgKind
    tokens: dict[str, str] = field(default_factory=dict)


@dataclass
class World:
    client: TestClient
    auth: TokenAuthenticator

    def org(self, kind: OrgKind = OrgKind.BUYER, status: str = "active") -> Org:
        org_id = uuid.uuid4()
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO organisations (id, kind, name, status)"
                    " VALUES (:id, :kind, :name, :status)"
                ),
                {"id": org_id, "kind": kind.value, "name": f"org-{org_id}", "status": status},
            )
        return Org(org_id, kind)

    def user(self, org: Org, *permissions: str) -> dict[str, str]:
        token = uuid.uuid4().hex
        self.auth.tokens[token] = Principal(
            user_id=uuid.uuid4(),
            org_id=org.id,
            org_kind=org.kind,
            permissions=frozenset(permissions),
        )
        return {"Authorization": f"Bearer {token}"}

    def principal(self, headers: dict[str, str]) -> Principal:
        return self.auth.tokens[headers["Authorization"].removeprefix("Bearer ")]

    def entitle(self, org: Org, *capabilities: str) -> None:
        with owner_engine().begin() as conn:
            for cap in capabilities:
                conn.execute(
                    text(
                        "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                        " VALUES (:org, :cap, 'test') ON CONFLICT DO NOTHING"
                    ),
                    {"org": org.id, "cap": cap},
                )

    def switch_off(self, org: Org, capability: str) -> None:
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO organisation_capability_settings (org_id, capability_id, enabled)"
                    " VALUES (:org, :cap, false)"
                ),
                {"org": org.id, "cap": capability},
            )


@pytest.fixture(scope="session")
def world() -> Iterator[World]:
    _rebuild_database()
    auth = TokenAuthenticator()
    app = create_app(extra_packages=EXTRA, authenticator=auth)
    sync_registry(app.state.registry)
    with TestClient(app) as client:
        yield World(client=client, auth=auth)


@pytest.fixture(scope="module")
def acx(world: World) -> Iterator[Any]:
    """App with real sessions and the real permission resolver (access-control tests)."""
    from app.integrations.messaging import Messaging, SimulatedMessenger
    from tests.access_harness import Acx

    outbox = SimulatedMessenger()
    app = create_app(extra_packages=EXTRA, messaging=Messaging(email=outbox, sms=outbox))
    with TestClient(app) as client:
        yield Acx(client, world)
