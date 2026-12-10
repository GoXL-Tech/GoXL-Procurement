"""A vendor applies to a company by itself (found by the company's GSTIN); the company
accepts it into the two-step check or declines."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import (
    API,
    Vendor,
    act,
    buyer,
    check,
    checker,
    invite,
    random_gstin,
    register,
    staff,
)


def with_gstin(acx: Acx) -> tuple[Buyer, str]:
    """A licensed buyer company with a GSTIN on its profile."""
    b = buyer(acx)
    gstin, pan = random_gstin()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_profiles (org_id, org_kind, legal_name, gstin, pan)"
                " VALUES (:o, 'buyer', 'Meridian Infra', :g, :p)"
            ),
            {"o": b.org_id, "g": gstin, "p": pan},
        )
    return b, gstin


def apply(acx: Acx, v: Vendor, gstin: str, note: str | None = "We supply TMT bars") -> Any:
    return acx.client.post(
        f"{API}/vendors/me/applications",
        json={"company_gstin": gstin.lower(), "note": note},
        headers=v.h,
    )


def test_vendor_applies_and_company_accepts_into_two_steps(acx: Acx) -> None:
    b, gstin = with_gstin(acx)
    v = register(acx)
    r = apply(acx, v, gstin)
    assert r.status_code == 201, r.text
    rel = r.json()
    assert (rel["status"], rel["initiated_by"], rel["status_reason"]) == (
        "applied",
        "vendor",
        "We supply TMT bars",
    )
    assert rel["buyer_name"] == f"org-{b.org_id}"
    rows = acx.client.get(
        f"{API}/vendors/relationships", params={"status": "applied"}, headers=b.admin
    ).json()
    assert [x["id"] for x in rows] == [rel["id"]]
    counts = acx.client.get(f"{API}/vendors/relationships/summary", headers=b.admin).json()
    assert counts["applications"] == 1
    path = f"vendors/relationships/{rel['id']}"
    assert act(acx, b.admin, f"{path}/check/mark_checked")[0] == 409  # accept first
    assert act(acx, b.admin, f"{path}/application/accept_application")[1] == {
        "status": "pending_check"
    }
    assert check(acx, checker(acx, b), b, v, rel["id"]) == 200
    assert act(acx, b.admin, f"{path}/approve")[1] == {"status": "approved"}
    history = acx.client.get(f"{API}/{path}", headers=b.admin).json()["history"]
    assert [h["to_status"] for h in history] == [
        "applied",
        "pending_check",
        "pending_approval",
        "approved",
    ]


def test_decline_withdraw_and_reapply(acx: Acx) -> None:
    b, gstin = with_gstin(acx)
    v = register(acx)
    rel = apply(acx, v, gstin).json()
    path = f"vendors/relationships/{rel['id']}/application/decline_application"
    assert act(acx, b.admin, path)[0] == 409  # reason required
    assert act(acx, b.admin, path, reason="not needed now")[1] == {"status": "rejected"}
    r = apply(acx, v, gstin)
    assert r.status_code == 409 and "turned down" in r.json()["detail"]
    assert invite(acx, b, v)["status"] == "invited"  # the company can still invite later
    # Withdrawing an open application lets the vendor apply again later.
    _, gstin2 = with_gstin(acx)
    rel2 = apply(acx, v, gstin2).json()
    assert apply(acx, v, gstin2).status_code == 409  # already open
    assert act(acx, v.h, f"vendors/me/relationships/{rel2['id']}/withdraw")[1] == {
        "status": "inactive"
    }
    assert apply(acx, v, gstin2).json()["status"] == "applied"


def test_only_active_companies_by_exact_gstin(acx: Acx) -> None:
    v = register(acx)
    gstin, _ = random_gstin()
    assert apply(acx, v, gstin).status_code == 404  # nobody has this GSTIN
    other_vendor = register(acx)
    assert apply(acx, v, other_vendor.gstin).status_code == 404  # vendors are not companies
    b, company_gstin = with_gstin(acx)
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE organisations SET status = 'suspended' WHERE id = :o"), {"o": b.org_id}
        )
    assert apply(acx, v, company_gstin).status_code == 404


def test_blacklisted_vendor_cannot_apply(acx: Acx) -> None:
    b, gstin = with_gstin(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, b.admin, f"vendors/relationships/{rel}/blacklist", reason="fraud")[0] == 200
    assert apply(acx, v, gstin).status_code == 409


def test_open_application_limit(acx: Acx) -> None:
    v = register(acx)
    with owner_engine().begin() as conn:
        for _ in range(20):
            org = acx.world.org()
            conn.execute(
                text(
                    "INSERT INTO buyer_vendor_relationships (id, org_id, vendor_org_id,"
                    " buyer_name, status, initiated_by) VALUES (:i, :o, :v, 'x', 'applied',"
                    " 'vendor')"
                ),
                {"i": uuid.uuid4(), "o": org.id, "v": v.org_id},
            )
    _, gstin = with_gstin(acx)
    r = apply(acx, v, gstin)
    assert r.status_code == 409 and "20 open applications" in r.json()["detail"]


def test_who_may_answer(acx: Acx) -> None:
    b, gstin = with_gstin(acx)
    v, other = register(acx), register(acx)
    rel = apply(acx, v, gstin).json()
    viewer = staff(acx, b, "vendors.view")
    path = f"vendors/relationships/{rel['id']}/application/accept_application"
    assert act(acx, viewer, path)[0] == 403
    assert act(acx, other.h, f"vendors/me/relationships/{rel['id']}/withdraw")[0] == 404
    assert act(acx, buyer(acx).admin, path)[0] == 404  # another company
