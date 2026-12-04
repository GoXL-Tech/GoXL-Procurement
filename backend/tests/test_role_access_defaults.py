"""Role access defaults adopted from the prototype (role-screen-access.md)."""

from __future__ import annotations

from tests.access_harness import Acx
from tests.vendor_helpers import API, buyer, invite, register


def test_procurement_roles_see_vendor_management_but_cannot_change_it(acx: Acx) -> None:
    b = buyer(acx)
    invite(acx, b, register(acx))
    for role in ("procurement_manager", "procurement_officer"):
        _, h = acx.member(b, role)
        assert acx.client.get(f"{API}/vendors/relationships", headers=h).status_code == 200
        r = acx.client.post(f"{API}/vendors/relationships", json={"gstin": "x" * 15}, headers=h)
        assert r.status_code == 403  # adding / inviting stays with the Super Admin


def test_roles_without_the_screen_still_have_no_access(acx: Acx) -> None:
    b = buyer(acx)
    for role in ("ceo", "accounts_finance", "project_manager", "store_manager"):
        _, h = acx.member(b, role)
        assert acx.client.get(f"{API}/vendors/relationships", headers=h).status_code == 403


def test_the_super_admin_can_take_the_default_away(acx: Acx) -> None:
    b = buyer(acx)
    uid, h = acx.member(b, "procurement_officer")
    r = acx.client.put(
        f"{API}/access/users/{uid}/overrides", json={"deny": ["vendors.view"]}, headers=b.admin
    )
    assert r.status_code == 204, r.text
    assert acx.client.get(f"{API}/vendors/relationships", headers=h).status_code == 403
