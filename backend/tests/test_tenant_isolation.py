"""Founder condition: tenant isolation tests before business features (SEC-T01…T07)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.core.db import tenant_session
from app.core.principal import OrgKind
from tests.conftest import Org, World

WRITE = "refmod.write"


Pair = tuple[Org, dict[str, str], Org, dict[str, str]]


@pytest.fixture
def two_buyers(world: World) -> Pair:
    a, b = world.org(), world.org()
    world.entitle(a, "refmod.basic")
    world.entitle(b, "refmod.basic")
    return a, world.user(a, WRITE), b, world.user(b, WRITE)


def create(world: World, headers: dict[str, str], name: str) -> str:
    r = world.client.post("/api/v1/refmod/items", json={"name": name}, headers=headers)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_other_tenant_cannot_read_by_id(world: World, two_buyers: Pair) -> None:
    _, ha, _, hb = two_buyers
    item = create(world, ha, "a-secret")
    assert world.client.get(f"/api/v1/refmod/items/{item}", headers=ha).status_code == 200
    assert world.client.get(f"/api/v1/refmod/items/{item}", headers=hb).status_code == 404


def test_other_tenant_list_excludes_rows(world: World, two_buyers: Pair) -> None:
    _, ha, _, hb = two_buyers
    create(world, ha, "only-a")
    names = [i["name"] for i in world.client.get("/api/v1/refmod/items", headers=hb).json()]
    assert "only-a" not in names


def test_other_tenant_cannot_update_or_delete(world: World, two_buyers: Pair) -> None:
    _, ha, _, hb = two_buyers
    item = create(world, ha, "original")
    r = world.client.patch(f"/api/v1/refmod/items/{item}", json={"name": "x"}, headers=hb)
    assert r.status_code == 404
    assert world.client.delete(f"/api/v1/refmod/items/{item}", headers=hb).status_code == 404
    assert world.client.get(f"/api/v1/refmod/items/{item}", headers=ha).json()["name"] == "original"


def test_client_supplied_tenant_id_is_ignored(world: World, two_buyers: Pair) -> None:
    a, ha, _, hb = two_buyers
    create(world, ha, "a-row")
    spoof = {**hb, "X-Org-Id": str(a.id), "X-Tenant-Id": str(a.id)}
    r = world.client.get(f"/api/v1/refmod/items?org_id={a.id}", headers=spoof)
    assert r.status_code == 200
    assert "a-row" not in [i["name"] for i in r.json()]
    # A body field naming another org has no effect on where the row is written.
    r = world.client.post(
        "/api/v1/refmod/items", json={"name": "b-row", "org_id": str(a.id)}, headers=hb
    )
    assert r.status_code == 201
    assert "b-row" not in [
        i["name"] for i in world.client.get("/api/v1/refmod/items", headers=ha).json()
    ]


def test_rls_blocks_cross_tenant_sql_even_without_app_filters(
    world: World, two_buyers: Pair
) -> None:
    """Unfiltered SQL under tenant B neither sees nor changes tenant A's rows."""
    a, ha, b, _ = two_buyers
    create(world, ha, "rls-a")
    with tenant_session(org_id=b.id, org_kind=OrgKind.BUYER) as db:
        assert "rls-a" not in db.execute(text("SELECT name FROM ref_items")).scalars().all()
        db.execute(text("UPDATE ref_items SET name = 'hacked'"))
        db.execute(text("DELETE FROM ref_items"))
    with tenant_session(org_id=a.id, org_kind=OrgKind.BUYER) as db:
        assert db.execute(text("SELECT name FROM ref_items")).scalars().all() == ["rls-a"]


def test_rls_rejects_insert_into_another_tenant(world: World, two_buyers: Pair) -> None:
    a, _, b, _ = two_buyers
    with pytest.raises(ProgrammingError, match="row-level security"):
        with tenant_session(org_id=b.id, org_kind=OrgKind.BUYER) as db:
            db.execute(
                text("INSERT INTO ref_items (id, org_id, name) VALUES (:id, :org, 'x')"),
                {"id": uuid.uuid4(), "org": a.id},
            )


def test_no_tenant_context_sees_nothing(world: World, two_buyers: Pair) -> None:
    _, ha, _, _ = two_buyers
    create(world, ha, "ctx-less")
    with tenant_session(org_id=None, org_kind=None) as db:
        assert db.execute(text("SELECT count(*) FROM ref_items")).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM organisations")).scalar_one() == 0


def test_tenant_sees_only_its_own_organisation_row(world: World, two_buyers: Pair) -> None:
    a, _, _, _ = two_buyers
    with tenant_session(org_id=a.id, org_kind=OrgKind.BUYER) as db:
        assert db.execute(text("SELECT id FROM organisations")).scalars().all() == [a.id]


def test_platform_context_cannot_read_tenant_business_rows(world: World, two_buyers: Pair) -> None:
    _, ha, _, _ = two_buyers
    create(world, ha, "platform-should-not-see")
    platform = world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=platform.id, org_kind=OrgKind.PLATFORM) as db:
        assert db.execute(text("SELECT count(*) FROM ref_items")).scalar_one() == 0


def test_unauthenticated_request_rejected(world: World) -> None:
    assert world.client.get("/api/v1/refmod/items").status_code == 401
    assert world.client.get("/api/v1/me/capabilities").status_code == 401
