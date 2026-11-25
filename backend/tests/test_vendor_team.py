"""Several users per vendor company: the Vendor Admin adds, disables and re-enables
colleagues."""

from __future__ import annotations

import re
import uuid
from typing import Any

from tests.access_harness import PW, Acx
from tests.vendor_helpers import API, Vendor, buyer, register


def add(acx: Acx, v: Vendor, *, admin: bool = False, email: str | None = None) -> Any:
    email = email or f"colleague{uuid.uuid4().hex[:8]}@example.com"
    return acx.client.post(
        f"{API}/vendors/me/team",
        json={"full_name": "Priya Nair", "email": email, "admin": admin},
        headers=v.h,
    )


def set_password(acx: Acx, email: str) -> dict[str, str]:
    mail = [m for m in acx.client.app.state.messaging.email.sent if m.to == email][-1]  # type: ignore[attr-defined]
    assert mail.subject == "You have been added to your company's vendor account"
    token = re.search(r"#token=([A-Za-z0-9_\-]+)", mail.body).group(1)  # type: ignore[union-attr]
    r = acx.client.post(
        f"{API}/auth/password-reset/confirm", json={"token": token, "new_password": PW}
    )
    assert r.status_code == 204, r.text
    return acx.login(email)


def test_registrant_is_vendor_admin_and_adds_colleagues(acx: Acx) -> None:
    v = register(acx)
    team = acx.client.get(f"{API}/vendors/me/team", headers=v.h).json()
    assert [(m["user_id"], m["admin"]) for m in team] == [(str(v.user_id), True)]
    r = add(acx, v)
    assert r.status_code == 201, r.text
    member = r.json()
    assert (member["roles"], member["admin"], member["status"]) == (["vendor"], False, "active")
    assert "token" not in str(member)  # the link goes only to the colleague's email
    h = set_password(acx, member["email"])
    # The colleague works in the Vendor Portal of the same company ...
    profile = acx.client.get(f"{API}/vendors/me/profile", headers=h).json()
    assert profile["org_id"] == str(v.org_id)
    # ... but does not manage the team.
    assert acx.client.get(f"{API}/vendors/me/team", headers=h).status_code == 403
    assert add(acx, Vendor(v.org_id, v.user_id, v.gstin, h)).status_code == 403
    assert len(acx.client.get(f"{API}/vendors/me/team", headers=v.h).json()) == 2
    assert "access.roles_changed" in [a for a, _ in acx.audit(v.org_id)]


def test_second_admin_can_manage_team(acx: Acx) -> None:
    v = register(acx)
    member = add(acx, v, admin=True).json()
    assert member["roles"] == ["vendor", "vendor_admin"]
    h = set_password(acx, member["email"])
    assert acx.client.get(f"{API}/vendors/me/team", headers=h).status_code == 200


def test_disable_and_enable_colleague(acx: Acx) -> None:
    v = register(acx)
    member = add(acx, v).json()
    h = set_password(acx, member["email"])
    path = f"{API}/vendors/me/team/{member['user_id']}/status"
    r = acx.client.put(path, json={"status": "disabled", "reason": "left the company"}, headers=v.h)
    assert r.status_code == 204
    assert acx.client.get(f"{API}/vendors/me/profile", headers=h).status_code == 401
    r = acx.client.post(f"{API}/auth/login", json={"identifier": member["email"], "password": PW})
    assert r.status_code == 401
    assert acx.client.put(path, json={"status": "active"}, headers=v.h).status_code == 204
    assert (
        acx.client.get(f"{API}/vendors/me/profile", headers=acx.login(member["email"])).status_code
        == 200
    )
    # Nobody can disable themselves.
    own = f"{API}/vendors/me/team/{v.user_id}/status"
    assert acx.client.put(own, json={"status": "disabled"}, headers=v.h).status_code == 403


def test_team_is_private_and_vendor_only(acx: Acx) -> None:
    v1, v2 = register(acx), register(acx)
    member = add(acx, v1).json()
    path = f"{API}/vendors/me/team/{member['user_id']}/status"
    assert acx.client.put(path, json={"status": "disabled"}, headers=v2.h).status_code == 404
    assert [
        m["user_id"] for m in acx.client.get(f"{API}/vendors/me/team", headers=v2.h).json()
    ] == [str(v2.user_id)]
    b = buyer(acx)
    assert acx.client.get(f"{API}/vendors/me/team", headers=b.admin).status_code == 404


def test_email_used_once(acx: Acx) -> None:
    v = register(acx)
    email = f"dup{uuid.uuid4().hex[:8]}@example.com"
    assert add(acx, v, email=email).status_code == 201
    assert add(acx, v, email=email).status_code == 409
