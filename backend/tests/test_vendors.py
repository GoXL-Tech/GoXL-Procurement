"""Vendors: registration, each company's two-step approval and procurement eligibility
(contract X1). ADR-0016: companies check and approve their own vendors; GoXL does not."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.errors import NotAvailable
from app.core.principal import OrgKind
from app.modules.vendors.public import eligible_vendors, is_eligible
from tests.access_harness import PW, Acx, Buyer
from tests.vendor_helpers import (
    API,
    Vendor,
    act,
    approved_relationship,
    buyer,
    check,
    checker,
    ensure_docs,
    invite,
    register,
    review_doc,
    staff,
    ticket,
    upload_doc,
    vendor_form,
)


@pytest.fixture
def buyer_db() -> Iterator[Any]:
    """Factory: a session in a buyer's tenant context (as rfq / purchase_orders would use)."""
    sessions: list[Any] = []

    def open_for(b: Buyer) -> Any:
        cm = tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id)
        sessions.append(cm)
        return cm.__enter__()

    yield open_for
    for cm in reversed(sessions):
        cm.__exit__(None, None, None)


def accept_invitation(acx: Acx, b: Buyer, v: Vendor, **over: Any) -> str:
    rel = str(invite(acx, b, v, **over)["id"])
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept") == (
        200,
        {"status": "pending_check"},
    )
    return rel


# -- registration ---------------------------------------------------------------------------


def test_vendor_registration_creates_vendor_with_vendor_role(acx: Acx) -> None:
    r_ticket, email = ticket(acx)
    form = vendor_form()
    r = acx.client.post(
        f"{API}/vendors/register",
        json={"signup_ticket": r_ticket, "full_name": "Mehul Shah", "password": PW, "vendor": form},
    )
    assert r.status_code == 201, r.text
    assert "each company you work with checks them" in r.json()["message"]
    v = Vendor(*(r.json()[k] for k in ("org_id", "user_id")), form["gstin"], acx.login(email))
    profile = acx.client.get(f"{API}/vendors/me/profile", headers=v.h).json()
    assert profile["product_categories"] == ["structural_steel", "reinforcement_steel"]
    assert profile["gstin"] == v.gstin
    assert "verification_status" not in profile  # no GoXL verification any more
    with owner_engine().connect() as conn:
        roles = (
            conn.execute(
                text("SELECT role_code FROM user_roles WHERE user_id = :u"), {"u": v.user_id}
            )
            .scalars()
            .all()
        )
        settings = conn.scalar(
            text("SELECT count(*) FROM organisation_settings WHERE org_id = :o"), {"o": v.org_id}
        )
    assert sorted(roles) == ["vendor", "vendor_admin"]  # the registrant runs the vendor account
    assert settings == 0  # vendors have no buyer business model or rule settings
    assert ("vendors.registered", {"vendor_kind": "material_supplier"}) in acx.audit(v.org_id)


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"product_categories": [], "service_categories": []}, 422),  # BR-101
        ({"gstin": "27ABCDE1234F1Z"}, 422),
        ({"gstin": "27ABCDE1234F1ZX"}, 422),  # bad format
        ({"pan": "ZZZZZ9999Z"}, 422),  # PAN not inside GSTIN
        ({"vendor_kind": "wholesaler"}, 422),
        ({"verification_status": "approved"}, 422),  # unknown field
    ],
)
def test_registration_validation(acx: Acx, over: dict[str, Any], status: int) -> None:
    t, _ = ticket(acx)
    r = acx.client.post(
        f"{API}/vendors/register",
        json={"signup_ticket": t, "full_name": "X", "password": PW, "vendor": vendor_form(**over)},
    )
    assert r.status_code == status, r.text


def test_registration_ticket_single_use_and_gstin_unique(acx: Acx) -> None:
    t, _ = ticket(acx)
    form = vendor_form()
    body = {"signup_ticket": t, "full_name": "X", "password": PW, "vendor": form}
    assert acx.client.post(f"{API}/vendors/register", json=body).status_code == 201
    assert acx.client.post(f"{API}/vendors/register", json=body).status_code == 400
    t2, _ = ticket(acx)
    r = acx.client.post(f"{API}/vendors/register", json={**body, "signup_ticket": t2})
    assert r.status_code == 409
    assert "GSTIN" in r.json()["detail"]
    # the failed attempt rolled back, so its ticket can be used again with a new GSTIN
    r = acx.client.post(
        f"{API}/vendors/register", json={**body, "signup_ticket": t2, "vendor": vendor_form()}
    )
    assert r.status_code == 201


# -- vendor's own profile ----------------------------------------------------------------


def test_vendor_edits_profile_but_not_identity(acx: Acx) -> None:
    v = register(acx)
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={
            "service_categories": ["Erection & Fabrication"],
            "vendor_kind": "both",
            "city": "Nashik",
        },
        headers=v.h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["service_categories"] == ["erection_fabrication"]
    r = acx.client.patch(
        f"{API}/vendors/me/profile", json={"gstin": "27AAAAA1111A1Z5"}, headers=v.h
    )
    assert r.status_code == 422
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={"product_categories": [], "service_categories": []},
        headers=v.h,
    )
    assert r.status_code == 422
    with pytest.raises(DBAPIError, match="cannot be changed here"):
        with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
            db.execute(
                text("UPDATE vendor_profiles SET gstin = '27AAAAA1111A1Z5' WHERE org_id = :o"),
                {"o": v.org_id},
            )


def test_vendor_routes_are_vendor_only_and_goxl_has_no_vendor_routes(acx: Acx) -> None:
    b = buyer(acx)
    assert acx.client.get(f"{API}/vendors/me/profile", headers=b.admin).status_code == 404
    v = register(acx)
    assert acx.client.get(f"{API}/vendors/relationships", headers=v.h).status_code == 404
    assert acx.client.get(f"{API}/vendors/directory", headers=v.h).status_code == 404
    plat = acx.platform_admin()
    for path in ("platform/vendors", f"platform/vendors/{v.org_id}", "vendors/relationships"):
        assert acx.client.get(f"{API}/{path}", headers=plat).status_code == 404
    r = acx.client.post(f"{API}/platform/vendors/{v.org_id}/approve", json={}, headers=plat)
    assert r.status_code == 404


# -- the company's two-step approval -----------------------------------------------------


def test_full_two_step_flow_and_eligibility(acx: Acx, buyer_db: Any) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = invite(
        acx, b, v, categories=["Structural Steel"], vendor_code="V-001", payment_terms="30 days"
    )
    assert (rel["status"], rel["eligible"]) == ("invited", False)
    mine = acx.client.get(f"{API}/vendors/me/relationships", headers=v.h).json()
    assert [(m["id"], m["status"], m["payment_terms"]) for m in mine] == [
        (rel["id"], "invited", "30 days")
    ]
    assert "vendor_code" not in mine[0]  # company-internal fields are not shown to the vendor
    rid = rel["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rid}/accept")[1] == {"status": "pending_check"}

    # Step 2 cannot happen before step 1.
    code, body = act(acx, b.admin, f"vendors/relationships/{rid}/approve")
    assert code == 409 and "pending_check" in body["detail"]
    # Step 1 needs this company's acceptance of GST certificate and PAN.
    code, body = act(acx, b.admin, f"vendors/relationships/{rid}/check/mark_checked")
    assert code == 409 and "gst certificate, pan card" in body["detail"]
    docs = ensure_docs(acx, v)
    assert review_doc(acx, b.admin, rid, docs["gst_certificate"]) == 200
    code, body = act(acx, b.admin, f"vendors/relationships/{rid}/check/mark_checked")
    assert code == 409 and body["detail"].endswith("pan card")
    assert review_doc(acx, b.admin, rid, docs["pan_card"]) == 200
    pm = checker(acx, b)  # V6: the Procurement Manager checks by default
    assert act(acx, pm, f"vendors/relationships/{rid}/check/mark_checked", reason="ok") == (
        200,
        {"status": "pending_approval"},
    )
    assert act(acx, b.admin, f"vendors/relationships/{rid}/approve") == (
        200,
        {"status": "approved"},
    )
    detail = acx.client.get(f"{API}/vendors/relationships/{rid}", headers=b.admin).json()
    assert detail["eligible"] is True and detail["check_note"] == "ok"
    assert detail["contact_name"] == "Mehul Shah"
    assert [h["to_status"] for h in detail["history"]] == [
        "invited",
        "pending_check",
        "pending_approval",
        "approved",
    ]

    db = buyer_db(b)
    assert is_eligible(db, b.org_id, v.org_id)
    assert [x.vendor_org_id for x in eligible_vendors(db, b.org_id, ["STRUCTURAL_STEEL"])] == [
        v.org_id
    ]
    found = eligible_vendors(db, b.org_id, ["reinforcement_steel"])
    assert [x.vendor_org_id for x in found] == [v.org_id]
    assert eligible_vendors(db, b.org_id, ["cement"]) == []

    counts = acx.client.get(f"{API}/vendors/relationships/summary", headers=b.admin).json()
    assert counts["registered"] == 1 and counts["approved_eligible"] == 1
    with owner_engine().connect() as conn:
        events = (
            conn.execute(
                text("SELECT payload->>'to' FROM outbox_events WHERE org_id = :o ORDER BY id"),
                {"o": b.org_id},
            )
            .scalars()
            .all()
        )
    assert events == ["invited", "pending_approval", "approved"]


def test_checker_and_approver_are_separate_rights(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = accept_invitation(acx, b, v)
    checker = staff(acx, b, "vendors.view", "vendors.relationship.check")
    approver = staff(acx, b, "vendors.view", "vendors.relationship.approve")
    viewer = staff(acx, b, "vendors.view")
    assert act(acx, approver, f"vendors/relationships/{rel}/check/mark_checked")[0] == 403
    docs = ensure_docs(acx, v)
    assert review_doc(acx, viewer, rel, docs["pan_card"]) == 403
    assert check(acx, checker, b, v, rel) == 200
    assert act(acx, checker, f"vendors/relationships/{rel}/approve")[0] == 403
    assert act(acx, approver, f"vendors/relationships/{rel}/approve")[0] == 200
    history = acx.client.get(f"{API}/vendors/relationships/{rel}", headers=b.admin).json()
    assert history["approved_at"] is not None and history["checked_at"] is not None


def test_info_requests_send_the_vendor_back_to_the_check(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = accept_invitation(acx, b, v)
    path = f"vendors/relationships/{rel}"
    assert act(acx, b.admin, f"{path}/check/request_info")[0] == 409  # reason required
    assert act(acx, b.admin, f"{path}/check/request_info", reason="send ISO cert")[0] == 200
    mine = acx.client.get(f"{API}/vendors/me/relationships", headers=v.h).json()[0]
    assert (mine["status"], mine["status_reason"]) == ("info_requested", "send ISO cert")
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/respond", note="uploaded")[1] == {
        "status": "pending_check"
    }
    assert check(acx, b.admin, b, v, rel) == 200
    # The approver can also ask; the answer goes back through the check.
    assert act(acx, b.admin, f"{path}/request_info", reason="confirm capacity")[0] == 200
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/respond", note="500 t/month")[0] == 200
    assert act(acx, b.admin, f"{path}/approve")[0] == 409  # must be checked again
    assert act(acx, b.admin, f"{path}/check/mark_checked")[0] == 200
    assert act(acx, b.admin, f"{path}/reject", reason="no capacity")[1] == {"status": "rejected"}
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 409
    assert invite(acx, b, v)["status"] == "invited"  # a rejected vendor can be invited again
    r = acx.client.post(f"{API}/vendors/relationships", json={"gstin": v.gstin}, headers=b.admin)
    assert r.status_code == 409  # already open


def test_vendor_declines_invitation(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/decline")[1] == {"status": "inactive"}
    assert act(acx, b.admin, f"vendors/relationships/{rel}/check/mark_checked")[0] == 409


def test_each_company_decides_for_itself(acx: Acx, buyer_db: Any) -> None:
    b1, v, rel1 = approved_relationship(acx)
    b2 = buyer(acx)
    rel2 = accept_invitation(acx, b2, v)
    db1, db2 = buyer_db(b1), buyer_db(b2)
    assert is_eligible(db1, b1.org_id, v.org_id)
    assert not is_eligible(db2, b2.org_id, v.org_id)  # b2 has not checked or approved yet
    # b1's document acceptance does not count for b2.
    code, body = act(acx, b2.admin, f"vendors/relationships/{rel2}/check/mark_checked")
    assert code == 409 and "gst certificate" in body["detail"]
    assert check(acx, checker(acx, b2), b2, v, rel2) == 200
    assert act(acx, b2.admin, f"vendors/relationships/{rel2}/approve")[0] == 200
    assert is_eligible(db2, b2.org_id, v.org_id)
    # Suspension by one company affects only that company.
    path1 = f"vendors/relationships/{rel1}"
    assert act(acx, b1.admin, f"{path1}/suspend", reason="late deliveries")[0] == 200
    assert not is_eligible(db1, b1.org_id, v.org_id)
    assert is_eligible(db2, b2.org_id, v.org_id)
    assert eligible_vendors(db1, b1.org_id) == []
    assert act(acx, b1.admin, f"{path1}/reinstate")[0] == 200
    assert is_eligible(db1, b1.org_id, v.org_id)
    counts = acx.client.get(f"{API}/vendors/relationships/summary", headers=b1.admin).json()
    assert counts["approved_eligible"] == 1 and counts["suspended"] == 0


def test_vendor_code_unique_per_company(acx: Acx) -> None:
    b = buyer(acx)
    v1, v2 = register(acx), register(acx)
    invite(acx, b, v1, vendor_code="V-9")
    r = acx.client.post(
        f"{API}/vendors/relationships",
        json={"gstin": v2.gstin, "vendor_code": "V-9"},
        headers=b.admin,
    )
    assert r.status_code == 409
    invite(acx, buyer(acx), v2, vendor_code="V-9")  # another company may use the same code


# -- isolation -----------------------------------------------------------------------------


def test_companies_never_see_each_others_vendors(acx: Acx) -> None:
    b1, v, rel1 = approved_relationship(acx)
    b2 = buyer(acx)
    path = f"{API}/vendors/relationships/{rel1}"
    assert acx.client.get(path, headers=b2.admin).status_code == 404
    assert act(acx, b2.admin, f"vendors/relationships/{rel1}/suspend", reason="x")[0] == 404
    assert acx.client.get(f"{API}/vendors/relationships", headers=b2.admin).json() == []
    with tenant_session(org_id=b2.org_id, org_kind=OrgKind.BUYER) as db:
        for table in (
            "buyer_vendor_relationships",
            "vendor_relationship_history",
            "vendor_document_reviews",
            "vendor_bank_account_checks",
            "vendor_documents",
            "vendor_bank_accounts",
        ):
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table  # noqa: S608
        assert (
            db.scalar(
                text("SELECT count(*) FROM vendor_profiles WHERE org_id = :o"), {"o": v.org_id}
            )
            == 0
        )
        assert not is_eligible(db, b2.org_id, v.org_id)
        with pytest.raises(NotAvailable):  # asking about another company is refused
            is_eligible(db, b1.org_id, v.org_id)


def test_goxl_platform_sees_no_vendor_data(acx: Acx) -> None:
    approved_relationship(acx)
    org = acx.world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=org.id, org_kind=OrgKind.PLATFORM) as db:
        for table in (
            "vendor_profiles",
            "buyer_vendor_relationships",
            "vendor_relationship_history",
            "vendor_documents",
            "vendor_document_reviews",
            "vendor_bank_accounts",
            "vendor_bank_account_checks",
        ):
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table  # noqa: S608


def test_vendor_cannot_answer_for_another_vendor_or_change_status(acx: Acx) -> None:
    b = buyer(acx)
    v1, v2 = register(acx), register(acx)
    rel = invite(acx, b, v1)["id"]
    assert act(acx, v2.h, f"vendors/me/relationships/{rel}/accept")[0] == 404
    assert acx.client.get(f"{API}/vendors/me/relationships", headers=v2.h).json() == []
    with tenant_session(org_id=v1.org_id, org_kind=OrgKind.VENDOR) as db:
        n = db.execute(
            text("UPDATE buyer_vendor_relationships SET status = 'approved' WHERE id = :r"),
            {"r": rel},
        ).rowcount  # type: ignore[attr-defined]
    assert n == 0


# -- directory, licensing and permissions ------------------------------------------------


def test_directory_minimal_card(acx: Acx) -> None:
    b = buyer(acx)
    name = f"Unique Cement Works {uuid.uuid4().hex[:8]}"
    v = register(acx, legal_name=name, product_categories=["Cement"])
    found = acx.client.get(
        f"{API}/vendors/directory", params={"q": name.lower()}, headers=b.admin
    ).json()
    assert [c["vendor_org_id"] for c in found] == [str(v.org_id)]
    assert set(found[0]) == {
        "vendor_org_id",
        "display_name",
        "gstin",
        "city",
        "state",
        "vendor_kind",
        "vendor_type",
        "product_categories",
        "service_categories",
        "claimed",
    }  # no contact details, PAN or bank data before a relationship (D12)
    by_gstin = acx.client.get(
        f"{API}/vendors/directory", params={"gstin": v.gstin}, headers=b.admin
    ).json()
    assert len(by_gstin) == 1


def test_unlicensed_company_404_and_missing_permission_403(acx: Acx) -> None:
    unlicensed = acx.buyer()
    r = acx.client.get(f"{API}/vendors/relationships", headers=unlicensed.admin)
    assert r.status_code == 404
    b = buyer(acx)
    officer = staff(acx, b)  # no vendor rights by default
    assert acx.client.get(f"{API}/vendors/relationships", headers=officer).status_code == 403
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, officer, f"vendors/relationships/{rel}/approve")[0] == 403
    viewer = staff(acx, b, "vendors.view", "vendors.manage")
    assert acx.client.get(f"{API}/vendors/relationships", headers=viewer).status_code == 200
    assert act(acx, viewer, f"vendors/relationships/{rel}/approve")[0] == 403


def test_super_admin_holds_every_company_permission(acx: Acx) -> None:
    b = buyer(acx)
    perms = set(acx.perms(b, b.admin_id))
    assert {
        "vendors.view",
        "vendors.manage",
        "vendors.relationship.check",
        "vendors.relationship.approve",
        "vendors.bank.view",
        "access.manage",
        "organisations.configure",
    } <= perms
    assert not any(p.endswith(("organisations.manage", "entitlements.manage")) for p in perms)


# -- founder decisions, 10 Dec 2026 --------------------------------------------------------


def test_procurement_manager_checks_and_never_the_same_person_approves(acx: Acx) -> None:
    """V6: the Procurement Manager checks new vendors by default. V12: the checker and
    the approver are always different people - the Super Admin included."""
    b = buyer(acx)
    v = register(acx)
    rel = accept_invitation(acx, b, v)
    path = f"vendors/relationships/{rel}"
    _, pm = acx.member(b, "procurement_manager")
    assert check(acx, pm, b, v, rel) == 200
    assert act(acx, pm, f"{path}/approve")[0] == 403  # no approval right by default
    v2 = register(acx)
    rel2 = accept_invitation(acx, b, v2)
    for doc in ensure_docs(acx, v2).values():
        assert review_doc(acx, b.admin, rel2, doc) == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel2}/check/mark_checked")[0] == 200
    # the Super Admin checked it ...
    code, body = act(acx, b.admin, f"vendors/relationships/{rel2}/approve")
    assert code == 409 and "checked this vendor" in body["detail"]  # ... so cannot approve
    assert act(acx, b.admin, f"{path}/approve") == (200, {"status": "approved"})


def test_only_super_admin_takes_a_vendor_off_the_blacklist_with_a_justification(
    acx: Acx,
) -> None:
    """V13."""
    b, v, rel = approved_relationship(acx)
    path = f"vendors/relationships/{rel}"
    assert act(acx, b.admin, f"{path}/blacklist", reason="fake GST invoices")[0] == 200
    approver = staff(acx, b, "vendors.view", "vendors.relationship.approve")
    reason = "Blacklisted by mistake: wrong vendor picked"
    assert act(acx, approver, f"{path}/remove_blacklist", reason=reason)[0] == 403
    assert act(acx, b.admin, f"{path}/remove_blacklist")[0] == 409  # justification needed
    assert act(acx, b.admin, f"{path}/remove_blacklist", reason="mistake")[0] == 409  # too short
    assert act(acx, b.admin, f"{path}/remove_blacklist", reason=reason) == (
        200,
        {"status": "inactive"},
    )
    assert act(acx, b.admin, f"{path}/remove_blacklist", reason=reason)[0] == 409  # not blacklisted
    detail = acx.client.get(f"{API}/{path}", headers=b.admin).json()
    assert (detail["history"][-1]["to_status"], detail["history"][-1]["reason"]) == (
        "inactive",
        reason,
    )
    # The company can invite it again; it goes through both steps afresh.
    assert invite(acx, b, v)["status"] == "invited"


def test_certificates_expiring_within_a_month_are_flagged_at_two_levels(acx: Acx) -> None:
    """V10: the vendor's own team and the company's chosen managers."""
    import datetime as dt

    from app.modules.vendors import expiry

    b, v, rel = approved_relationship(acx)
    today = expiry._today()
    soon = upload_doc(
        acx, v, "certificate", title="ISO 9001", valid_until=today + dt.timedelta(days=20)
    ).json()
    upload_doc(acx, v, "certificate", title="Far off", valid_until=today + dt.timedelta(days=90))
    mine = acx.client.get(f"{API}/vendors/me/expiring-documents", headers=v.h).json()
    assert [(d["id"], d["days_left"], d["name"]) for d in mine] == [
        (soon["id"], 20, "Certificate: ISO 9001")
    ]
    theirs = acx.client.get(f"{API}/vendors/expiring-documents", headers=b.admin).json()
    assert [(d["id"], d["relationship_id"]) for d in theirs] == [(soon["id"], rel)]
    other = buyer(acx)  # a company that does not work with the vendor sees nothing
    assert acx.client.get(f"{API}/vendors/expiring-documents", headers=other.admin).json() == []

    # Who at the company is alerted: the Procurement Manager unless the company chooses.
    url = f"{API}/vendors/alert-settings"
    got = acx.client.get(url, headers=b.admin).json()
    assert (got["alert_days"], got["roles"], got["users"]) == (30, ["procurement_manager"], [])
    head, _ = acx.member(b, "ceo")
    r = acx.client.put(url, json={"roles": ["ceo", "nobody"]}, headers=b.admin)
    assert r.status_code == 409
    assert acx.client.put(url, json={}, headers=b.admin).status_code == 409
    r = acx.client.put(
        url, json={"roles": ["procurement_manager", "ceo"], "users": [str(head)]}, headers=b.admin
    )
    assert r.status_code == 200, r.text
    assert (r.json()["roles"], r.json()["users"]) == (["ceo", "procurement_manager"], [str(head)])
    viewer = staff(acx, b, "vendors.view")
    assert acx.client.put(url, json={"roles": ["ceo"]}, headers=viewer).status_code == 403
