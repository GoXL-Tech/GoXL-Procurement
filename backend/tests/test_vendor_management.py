"""Vendor Management screen (JM p.13-14): fixed product categories, list filters and
columns, per-company blacklist, and vendors added by a company and claimed by email."""

from __future__ import annotations

import re
import uuid
from typing import Any

from tests.access_harness import PW, Acx, Buyer
from tests.vendor_helpers import (
    API,
    Vendor,
    act,
    approved_relationship,
    buyer,
    invite,
    random_gstin,
    register,
    staff,
    vendor_form,
)


def table(acx: Acx, b: Buyer, **params: Any) -> list[dict[str, Any]]:
    r = acx.client.get(f"{API}/vendors/relationships", params=params, headers=b.admin)
    assert r.status_code == 200, r.text
    return list(r.json())


def add_vendor(acx: Acx, b: Buyer, **over: Any) -> Any:
    form = vendor_form(contact_email=f"sales{uuid.uuid4().hex[:8]}@example.com", **over)
    return acx.client.post(
        f"{API}/vendors/relationships/add-vendor",
        json={"vendor": form, "vendor_code": f"V-{uuid.uuid4().hex[:4]}"},
        headers=b.admin,
    )


def claim(acx: Acx, email: str) -> dict[str, str]:
    """Follow the emailed claim link: set a password, sign in, open the portal."""
    sent = [m for m in acx.client.app.state.messaging.email.sent if m.to == email]  # type: ignore[attr-defined]
    assert sent, "no claim email"
    assert sent[-1].subject == "Claim your vendor account"
    token = re.search(r"#token=([A-Za-z0-9_\-]+)", sent[-1].body).group(1)  # type: ignore[union-attr]
    r = acx.client.post(
        f"{API}/auth/password-reset/confirm", json={"token": token, "new_password": PW}
    )
    assert r.status_code == 204, r.text
    h = acx.login(email)
    # Opening the Vendor Portal marks the account claimed.
    assert acx.client.get(f"{API}/vendors/me/dashboard", headers=h).status_code == 200
    return h


# -- categories ------------------------------------------------------------------------


def test_fixed_product_and_service_categories(acx: Acx) -> None:
    b = buyer(acx)
    cats = acx.client.get(f"{API}/vendors/categories", headers=b.admin).json()
    assert [c["group"] for c in cats].count("product") == 15
    assert [c["group"] for c in cats].count("service") == 12
    assert cats[0] == {"group": "product", "code": "structural_steel", "name": "Structural Steel"}
    assert {"group": "service", "code": "maintenance_amc", "name": "Maintenance / AMC"} in cats
    v = register(acx, product_categories=["cables & CONDUCTORS", "valves", "Valves"])
    profile = acx.client.get(f"{API}/vendors/me/profile", headers=v.h).json()
    assert profile["product_categories"] == ["cables_conductors", "valves"]
    r = acx.client.patch(
        f"{API}/vendors/me/profile", json={"product_categories": ["Timber"]}, headers=v.h
    )
    assert r.status_code == 422 and "Structural Steel" in r.json()["detail"]
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={"service_categories": ["civil & structural works", "Consultancy"]},
        headers=v.h,
    )
    assert r.json()["service_categories"] == ["civil_structural_works", "consultancy"]
    r = acx.client.patch(
        f"{API}/vendors/me/profile", json={"service_categories": ["Gardening"]}, headers=v.h
    )
    assert r.status_code == 422 and "Manpower Supply" in r.json()["detail"]
    # A company's own categories for a vendor: any of the 27.
    rel = invite(acx, b, v, categories=["Valves", "Inspection & Testing"])
    assert rel["categories"] == ["valves", "inspection_testing"]
    r = acx.client.patch(
        f"{API}/vendors/relationships/{rel['id']}", json={"categories": ["Steel"]}, headers=b.admin
    )
    assert r.status_code == 422


def test_unknown_product_category_refused_at_registration(acx: Acx) -> None:
    from tests.vendor_helpers import ticket

    t, _ = ticket(acx)
    r = acx.client.post(
        f"{API}/vendors/register",
        json={
            "signup_ticket": t,
            "full_name": "X",
            "password": PW,
            "vendor": vendor_form(product_categories=["TMT bars"]),
        },
    )
    assert r.status_code == 422


# -- list filters and columns ------------------------------------------------------------


def test_vendor_table_filters_and_columns(acx: Acx) -> None:
    b = buyer(acx)
    pune = register(acx, legal_name="Pune Valve Works", product_categories=["Valves"])
    surat = register(
        acx,
        legal_name="Surat Cement House",
        city="Surat",
        state="Gujarat",
        product_categories=["Cement"],
    )
    fab = register(
        acx,
        legal_name="Gujarat Fabricators",
        city="Vadodara",
        state="Gujarat",
        vendor_kind="service_provider",
        product_categories=[],
        service_categories=["Erection & Fabrication"],
    )
    for v in (pune, surat, fab):
        invite(acx, b, v)
    rows = table(acx, b)
    assert [r["vendor_name"] for r in rows] == [
        "Gujarat Fabricators",
        "Pune Valve Works",
        "Surat Cement House",
    ]
    assert {"performance_score", "on_time_pct", "orders"} <= set(rows[0])
    assert rows[0]["performance_score"] is None  # needs orders and deliveries (later)
    assert [r["vendor_name"] for r in table(acx, b, state="gujarat")] == [
        "Gujarat Fabricators",
        "Surat Cement House",
    ]
    assert [r["vendor_name"] for r in table(acx, b, category="Cement")] == ["Surat Cement House"]
    assert [r["vendor_name"] for r in table(acx, b, kind="service_provider")] == [
        "Gujarat Fabricators"
    ]
    assert [r["vendor_name"] for r in table(acx, b, q="valve")] == ["Pune Valve Works"]
    assert [r["vendor_name"] for r in table(acx, b, q=surat.gstin[:10])] == ["Surat Cement House"]
    assert [r["vendor_name"] for r in table(acx, b, q="surat")] == ["Surat Cement House"]
    assert table(acx, b, status="approved") == []
    assert len(table(acx, b, status="invited")) == 3


def test_summary_has_the_four_reference_boxes(acx: Acx) -> None:
    b, _, _ = approved_relationship(acx)
    other = register(acx)
    rel2 = invite(acx, b, other)["id"]
    assert act(acx, other.h, f"vendors/me/relationships/{rel2}/accept")[0] == 200
    third = register(acx)
    rel3 = invite(acx, b, third)["id"]
    assert act(acx, b.admin, f"vendors/relationships/{rel3}/blacklist", reason="fraud")[0] == 200
    counts = acx.client.get(f"{API}/vendors/relationships/summary", headers=b.admin).json()
    assert (
        counts["registered"],
        counts["approved_eligible"],
        counts["pending_verification"],
        counts["suspended_or_blacklisted"],
        counts["blacklisted"],
    ) == (3, 1, 1, 1, 1)


# -- blacklist ---------------------------------------------------------------------------


def test_blacklist_is_final_for_that_company_only(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    path = f"vendors/relationships/{rel}"
    assert act(acx, b.admin, f"{path}/blacklist")[0] == 409  # reason required
    assert act(acx, b.admin, f"{path}/blacklist", reason="forged documents")[1] == {
        "status": "blacklisted"
    }
    for action in ("reinstate", "approve", "deactivate", "suspend"):
        assert act(acx, b.admin, f"{path}/{action}", reason="x")[0] == 409, action
    r = acx.client.post(f"{API}/vendors/relationships", json={"gstin": v.gstin}, headers=b.admin)
    assert r.status_code == 409 and "blacklisted" in r.json()["detail"]
    assert table(acx, b, status="blacklisted")[0]["status_reason"] == "forged documents"
    # Another company is not affected.
    b2 = buyer(acx)
    assert invite(acx, b2, v)["status"] == "invited"
    # Only the approver may blacklist.
    checker = staff(acx, b2, "vendors.view", "vendors.relationship.check")
    rel2 = table(acx, b2)[0]["id"]
    assert act(acx, checker, f"vendors/relationships/{rel2}/blacklist", reason="x")[0] == 403


# -- a company adds a vendor; the vendor claims it ------------------------------------------


def test_company_adds_vendor_and_vendor_claims_account(acx: Acx) -> None:
    b = buyer(acx)
    r = add_vendor(acx, b, legal_name="Kalinga Steel Traders")
    assert r.status_code == 201, r.text
    rel = r.json()
    assert (rel["status"], rel["already_registered"], rel["claim_link_sent"]) == (
        "invited",
        False,
        True,
    )
    assert rel["claimed"] is False
    assert "token" not in str(rel)  # the link goes only to the vendor's email
    email = rel["contact_email"]
    # The vendor claims its account from the email and sees the invitation.
    h = claim(acx, email)
    mine = acx.client.get(f"{API}/vendors/me/relationships", headers=h).json()
    assert [(m["id"], m["status"]) for m in mine] == [(rel["id"], "invited")]
    profile = acx.client.get(f"{API}/vendors/me/profile", headers=h).json()
    assert profile["claimed_at"] is not None and profile["display_name"] == "Kalinga Steel Traders"
    detail = acx.client.get(f"{API}/vendors/relationships/{rel['id']}", headers=b.admin).json()
    assert detail["claimed"] is True
    # Then the normal journey: the vendor accepts, the company checks and approves.
    assert act(acx, h, f"vendors/me/relationships/{rel['id']}/accept")[0] == 200
    actions = [a for a, _ in acx.audit(b.org_id)]
    assert "vendors.vendor_added" in actions


def test_adding_an_existing_vendor_just_invites_it(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    sent_before = len(acx.client.app.state.messaging.email.sent)  # type: ignore[attr-defined]
    gstin = v.gstin
    form = vendor_form(gstin=gstin, pan=gstin[2:12], contact_email="someone@example.com")
    r = acx.client.post(
        f"{API}/vendors/relationships/add-vendor", json={"vendor": form}, headers=b.admin
    )
    assert r.status_code == 201, r.text
    assert (r.json()["already_registered"], r.json()["claim_link_sent"]) == (True, False)
    assert r.json()["vendor_org_id"] == str(v.org_id)
    assert len(acx.client.app.state.messaging.email.sent) == sent_before  # type: ignore[attr-defined]


def test_add_vendor_validation_and_permissions(acx: Acx) -> None:
    b = buyer(acx)
    form = vendor_form()
    form.pop("contact_email", None)
    r = acx.client.post(
        f"{API}/vendors/relationships/add-vendor", json={"vendor": form}, headers=b.admin
    )
    assert r.status_code == 422 and "contact email" in r.json()["detail"]
    assert add_vendor(acx, b, product_categories=["Timber"]).status_code == 422
    viewer = staff(acx, b, "vendors.view")
    r = acx.client.post(
        f"{API}/vendors/relationships/add-vendor",
        json={"vendor": vendor_form(contact_email="x@example.com")},
        headers=viewer,
    )
    assert r.status_code == 403
    # The same email cannot be used for two accounts.
    first = add_vendor(acx, b).json()
    gstin, pan = random_gstin()
    dup = vendor_form(gstin=gstin, pan=pan, contact_email=first["contact_email"])
    r = acx.client.post(
        f"{API}/vendors/relationships/add-vendor", json={"vendor": dup}, headers=b.admin
    )
    assert r.status_code == 409


def test_resend_claim_link(acx: Acx) -> None:
    b = buyer(acx)
    rel = add_vendor(acx, b).json()
    path = f"{API}/vendors/relationships/{rel['id']}/resend-claim"
    assert acx.client.post(path, headers=b.admin).status_code == 202
    sent = [
        m
        for m in acx.client.app.state.messaging.email.sent  # type: ignore[attr-defined]
        if m.to == rel["contact_email"]
    ]
    assert len(sent) == 2
    # Another company that later invites the same vendor cannot resend its link.
    b2 = buyer(acx)
    gst = acx.client.get(f"{API}/vendors/relationships/{rel['id']}", headers=b.admin).json()[
        "gstin"
    ]
    rel2 = acx.client.post(
        f"{API}/vendors/relationships", json={"gstin": gst}, headers=b2.admin
    ).json()
    r = acx.client.post(f"{API}/vendors/relationships/{rel2['id']}/resend-claim", headers=b2.admin)
    assert r.status_code == 409
    # Once claimed, no more links.
    claim(acx, rel["contact_email"])
    assert acx.client.post(path, headers=b.admin).status_code == 409


def test_self_registered_vendor_is_claimed(acx: Acx) -> None:
    v: Vendor = register(acx)
    assert acx.client.get(f"{API}/vendors/me/profile", headers=v.h).json()["claimed_at"]
    b = buyer(acx)
    rel = invite(acx, b, v)["id"]
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/resend-claim", headers=b.admin)
    assert r.status_code == 409
