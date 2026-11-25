"""Vendors acceptance tests (Phase 1, PR 7): registration, platform verification (Layer A),
buyer relationships (Layer B) and procurement eligibility (contract X1). ADR-0004."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.errors import NotAvailable
from app.core.principal import OrgKind
from app.modules.vendors.public import eligible_vendors, is_eligible
from tests.access_harness import PW, Acx, Buyer

API = "/api/v1"


def random_gstin() -> tuple[str, str]:
    n = uuid.uuid4().int
    letters = "".join(chr(65 + (n >> (5 * i)) % 26) for i in range(5))
    pan = f"{letters}{n % 10000:04d}F"
    return f"27{pan}1Z5", pan


def ticket(acx: Acx) -> tuple[str, str]:
    email = f"vendor{uuid.uuid4().hex[:10]}@example.com"
    r = acx.client.post(f"{API}/auth/otp/request", json={"channel": "email", "destination": email})
    assert r.status_code == 202, r.text
    sent = acx.client.app.state.messaging.email.sent[-1].body  # type: ignore[attr-defined]
    code = re.search(r"\b(\d{6})\b", sent).group(1)  # type: ignore[union-attr]
    r = acx.client.post(
        f"{API}/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": code}
    )
    return r.json()["signup_ticket"], email


def vendor_form(**over: Any) -> dict[str, Any]:
    gstin, pan = random_gstin()
    return {
        "legal_name": "Shree Steel Traders",
        "gstin": gstin,
        "pan": pan,
        "vendor_kind": "material_supplier",
        "vendor_type": "stockist",
        "product_categories": ["Structural Steel", "  TMT   bars "],
        "city": "Pune",
        "state": "Maharashtra",
        "contact_name": "Mehul Shah",
        **over,
    }


@dataclass
class Vendor:
    org_id: uuid.UUID
    user_id: uuid.UUID
    gstin: str
    h: dict[str, str]


def register(acx: Acx, **over: Any) -> Vendor:
    t, email = ticket(acx)
    form = vendor_form(**over)
    r = acx.client.post(
        f"{API}/vendors/register",
        json={"signup_ticket": t, "full_name": "Mehul Shah", "password": PW, "vendor": form},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return Vendor(
        uuid.UUID(body["org_id"]), uuid.UUID(body["user_id"]), form["gstin"], acx.login(email)
    )


def entitle(org_id: uuid.UUID) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                " VALUES (:o, 'vendors.management', 'test')"
            ),
            {"o": org_id},
        )


@pytest.fixture(scope="module")
def plat(acx: Acx) -> dict[str, str]:
    return acx.platform_admin()


def buyer(acx: Acx) -> Buyer:
    b = acx.buyer()
    entitle(b.org_id)
    return b


PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def upload_doc(acx: Acx, v: Vendor, doc_type: str, data: bytes = PDF, **form: Any) -> Any:
    files = {"file": (f"{doc_type}.pdf", data + uuid.uuid4().bytes, "application/pdf")}
    fields = {"doc_type": doc_type, **{k: str(val) for k, val in form.items()}}
    return acx.client.post(f"{API}/vendors/me/documents", data=fields, files=files, headers=v.h)


def accept_doc(
    acx: Acx,
    plat: dict[str, str],
    v: Vendor,
    doc_id: str,
    action: str = "accept",
    reason: str | None = None,
) -> int:
    return acx.client.post(
        f"{API}/platform/vendors/{v.org_id}/documents/{doc_id}/{action}",
        json={"reason": reason},
        headers=plat,
    ).status_code


def kyc(acx: Acx, plat: dict[str, str], v: Vendor) -> None:
    """Upload and accept the documents GoXL needs before approving a vendor (D14)."""
    have = {
        d["doc_type"]
        for d in acx.client.get(f"{API}/vendors/me/documents", headers=v.h).json()
        if d["status"] == "accepted" and not d["expired"]
    }
    for doc_type in ("gst_certificate", "pan_card"):
        if doc_type not in have:
            r = upload_doc(acx, v, doc_type)
            assert r.status_code == 201, r.text
            assert accept_doc(acx, plat, v, r.json()["id"]) == 200


def verify(
    acx: Acx,
    plat: dict[str, str],
    v: Vendor,
    action: str = "approve",
    reason: str | None = None,
    *,
    docs: bool = True,
) -> int:
    if action == "approve" and docs:
        kyc(acx, plat, v)
    r = acx.client.post(
        f"{API}/platform/vendors/{v.org_id}/{action}", json={"reason": reason}, headers=plat
    )
    return r.status_code


def invite(acx: Acx, b: Buyer, v: Vendor, **over: Any) -> dict[str, Any]:
    r = acx.client.post(
        f"{API}/vendors/relationships", json={"gstin": v.gstin, **over}, headers=b.admin
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def act(acx: Acx, h: dict[str, str], path: str, **body: Any) -> tuple[int, Any]:
    r = acx.client.post(f"{API}/{path}", json=body, headers=h)
    return r.status_code, r.json()


def approved_relationship(
    acx: Acx, plat: dict[str, str], b: Buyer | None = None
) -> tuple[Buyer, Vendor, str]:
    b = b or buyer(acx)
    v = register(acx)
    assert verify(acx, plat, v) == 200
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel}/approve")[0] == 200
    return b, v, rel


@pytest.fixture
def buyer_db(acx: Acx) -> Iterator[Any]:
    """Factory: a session in a buyer's tenant context (as rfq / purchase_orders would use)."""
    sessions: list[Any] = []

    def open_for(b: Buyer) -> Any:
        cm = tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=b.admin_id)
        sessions.append(cm)
        return cm.__enter__()

    yield open_for
    for cm in reversed(sessions):
        cm.__exit__(None, None, None)


# -- registration ---------------------------------------------------------------------------


def test_vendor_registration_creates_pending_vendor_with_vendor_role(acx: Acx) -> None:
    v = register(acx)
    assert acx.status(v.org_id) == "pending_activation"
    profile = acx.client.get(f"{API}/vendors/me/profile", headers=v.h).json()
    assert profile["verification_status"] == "pending_verification"
    assert profile["product_categories"] == ["structural steel", "tmt bars"]
    assert profile["gstin"] == v.gstin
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
    assert roles == ["vendor"]
    assert settings == 0  # vendors have no buyer business model or rule settings
    assert ("vendors.registered", {"vendor_kind": "material_supplier"}) in acx.audit(v.org_id)
    history = acx.client.get(f"{API}/vendors/me/verification", headers=v.h).json()["history"]
    assert [h["to_status"] for h in history] == ["pending_verification"]


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"product_categories": [], "service_categories": []}, 422),  # BR-101
        ({"gstin": "27ABCDE1234F1Z"}, 422),
        ({"gstin": "27ABCDE1234F1ZX"}, 422),  # bad format
        ({"pan": "ZZZZZ9999Z"}, 422),  # PAN not inside GSTIN
        ({"vendor_kind": "wholesaler"}, 422),
        ({"verification_status": "approved"}, 422),  # cannot self-approve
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


def test_vendor_edits_profile_but_not_identity_or_status(acx: Acx) -> None:
    v = register(acx)
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={"service_categories": ["Fabrication"], "vendor_kind": "both", "city": "Nashik"},
        headers=v.h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["service_categories"] == ["fabrication"]
    for field in ({"gstin": "27AAAAA1111A1Z5"}, {"verification_status": "approved"}):
        assert (
            acx.client.patch(f"{API}/vendors/me/profile", json=field, headers=v.h).status_code
            == 422
        )
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={"product_categories": [], "service_categories": []},
        headers=v.h,
    )
    assert r.status_code == 422
    # Even direct SQL as the application role cannot self-verify (database trigger).
    with pytest.raises(DBAPIError, match="set by the platform"):
        with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
            db.execute(
                text(
                    "UPDATE vendor_profiles SET verification_status = 'approved' WHERE org_id = :o"
                ),
                {"o": v.org_id},
            )


def test_vendor_routes_are_vendor_only(acx: Acx) -> None:
    b = buyer(acx)
    assert acx.client.get(f"{API}/vendors/me/profile", headers=b.admin).status_code == 404
    v = register(acx)
    # Vendor sessions reach no buyer route and no platform route.
    assert acx.client.get(f"{API}/vendors/relationships", headers=v.h).status_code == 404
    assert acx.client.get(f"{API}/vendors/directory", headers=v.h).status_code == 404
    assert acx.client.get(f"{API}/platform/vendors", headers=v.h).status_code == 404


# -- Layer A: platform verification --------------------------------------------------------


def test_platform_verification_lifecycle(acx: Acx, plat: dict[str, str]) -> None:
    v = register(acx)
    listed = acx.client.get(f"{API}/platform/vendors?status=pending_verification", headers=plat)
    assert str(v.org_id) in {x["org_id"] for x in listed.json()}
    assert verify(acx, plat, v, "suspend", "x") == 409  # not approved yet
    assert verify(acx, plat, v) == 200
    assert acx.status(v.org_id) == "active"  # first verification activates the vendor
    assert verify(acx, plat, v) == 409
    assert verify(acx, plat, v, "suspend") == 409  # reason required
    assert verify(acx, plat, v, "suspend", "GST registration cancelled") == 200
    assert verify(acx, plat, v, "reinstate") == 200
    assert verify(acx, plat, v, "blacklist", "fraudulent documents") == 200
    assert verify(acx, plat, v, "reinstate") == 409
    detail = acx.client.get(f"{API}/platform/vendors/{v.org_id}", headers=plat).json()
    assert [h["to_status"] for h in detail["history"]] == [
        "pending_verification",
        "approved",
        "suspended",
        "approved",
        "blacklisted",
    ]
    own = acx.client.get(f"{API}/vendors/me/verification", headers=v.h).json()
    assert own["verification_status"] == "blacklisted"
    assert own["reason"] == "fraudulent documents"
    actions = [a for a, _ in acx.audit(v.org_id)]
    assert "vendors.verification_blacklisted" in actions


def test_platform_routes_need_platform_and_permission(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    assert acx.client.get(f"{API}/platform/vendors", headers=b.admin).status_code == 404
    org = acx.world.org(OrgKind.PLATFORM)
    _uid, email = acx.user(org.id, kind=OrgKind.PLATFORM)
    no_perm = acx.login(email)
    assert acx.client.get(f"{API}/platform/vendors", headers=no_perm).status_code == 403
    assert verify(acx, no_perm, v, docs=False) == 403


def test_verification_history_is_append_only(acx: Acx, plat: dict[str, str]) -> None:
    v = register(acx)
    with pytest.raises(DBAPIError, match="append-only"):
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "UPDATE vendor_verification_history SET to_status = 'approved'"
                    " WHERE org_id = :o"
                ),
                {"o": v.org_id},
            )


# -- Layer B: buyer relationships ---------------------------------------------------------


def test_full_two_layer_flow_and_eligibility(acx: Acx, plat: dict[str, str], buyer_db: Any) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v, categories=["Steel"], vendor_code="V-001", payment_terms="30 days")
    assert rel["status"] == "invited"
    assert rel["eligible"] is False
    mine = acx.client.get(f"{API}/vendors/me/relationships", headers=v.h).json()
    assert [(m["id"], m["status"], m["payment_terms"]) for m in mine] == [
        (rel["id"], "invited", "30 days")
    ]
    assert "vendor_code" not in mine[0]  # buyer-internal fields are not shown to the vendor
    assert act(acx, v.h, f"vendors/me/relationships/{rel['id']}/accept")[0] == 200
    # Buyer approval refused while GoXL has not verified the vendor.
    code, body = act(acx, b.admin, f"vendors/relationships/{rel['id']}/approve")
    assert code == 409 and "not verified" in body["detail"]
    assert verify(acx, plat, v) == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel['id']}/approve") == (
        200,
        {"status": "approved"},
    )
    detail = acx.client.get(f"{API}/vendors/relationships/{rel['id']}", headers=b.admin).json()
    assert detail["eligible"] is True
    assert detail["contact_name"] == "Mehul Shah"
    assert [h["to_status"] for h in detail["history"]] == [
        "invited",
        "pending_approval",
        "approved",
    ]

    db = buyer_db(b)
    assert is_eligible(db, b.org_id, v.org_id)
    assert [x.vendor_org_id for x in eligible_vendors(db, b.org_id, ["STEEL"])] == [v.org_id]
    assert [x.vendor_org_id for x in eligible_vendors(db, b.org_id, ["tmt bars"])] == [v.org_id]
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
    assert events == ["invited", "approved"]


def test_request_info_reject_and_reinvite(acx: Acx, plat: dict[str, str]) -> None:
    b = buyer(acx)
    v = register(acx)
    assert verify(acx, plat, v) == 200
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel}/request_info")[0] == 409  # reason
    assert (
        act(acx, b.admin, f"vendors/relationships/{rel}/request_info", reason="send ISO cert")[0]
        == 200
    )
    mine = acx.client.get(f"{API}/vendors/me/relationships", headers=v.h).json()[0]
    assert (mine["status"], mine["status_reason"]) == ("info_requested", "send ISO cert")
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/respond", note="uploaded")[0] == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel}/reject", reason="no capacity")[0] == 200
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 409
    # A rejected relationship can be reopened by inviting again.
    assert invite(acx, b, v)["status"] == "invited"
    r = acx.client.post(f"{API}/vendors/relationships", json={"gstin": v.gstin}, headers=b.admin)
    assert r.status_code == 409  # already open


def test_vendor_declines_invitation(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/decline") == (200, {"status": "inactive"})
    assert act(acx, b.admin, f"vendors/relationships/{rel}/approve")[0] == 409


def test_suspend_reinstate_and_layer_a_suspension_hits_every_buyer(
    acx: Acx, plat: dict[str, str], buyer_db: Any
) -> None:
    b1, v, rel1 = approved_relationship(acx, plat)
    b2 = buyer(acx)
    rel2 = invite(acx, b2, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel2}/accept")[0] == 200
    assert act(acx, b2.admin, f"vendors/relationships/{rel2}/approve")[0] == 200
    db1, db2 = buyer_db(b1), buyer_db(b2)
    assert is_eligible(db1, b1.org_id, v.org_id) and is_eligible(db2, b2.org_id, v.org_id)

    # Buyer suspension affects only that buyer.
    assert (
        act(acx, b1.admin, f"vendors/relationships/{rel1}/suspend", reason="late deliveries")[0]
        == 200
    )
    assert not is_eligible(db1, b1.org_id, v.org_id)
    assert is_eligible(db2, b2.org_id, v.org_id)
    assert act(acx, b1.admin, f"vendors/relationships/{rel1}/reinstate")[0] == 200
    assert is_eligible(db1, b1.org_id, v.org_id)

    # Platform suspension makes the vendor ineligible for every buyer at once.
    assert verify(acx, plat, v, "suspend", "GST cancelled") == 200
    assert not is_eligible(db1, b1.org_id, v.org_id)
    assert not is_eligible(db2, b2.org_id, v.org_id)
    assert eligible_vendors(db2, b2.org_id) == []
    counts = acx.client.get(f"{API}/vendors/relationships/summary", headers=b2.admin).json()
    assert counts["suspended_or_blacklisted"] == 1


def test_vendor_code_unique_per_buyer(acx: Acx) -> None:
    b = buyer(acx)
    v1, v2 = register(acx), register(acx)
    invite(acx, b, v1, vendor_code="V-9")
    r = acx.client.post(
        f"{API}/vendors/relationships",
        json={"gstin": v2.gstin, "vendor_code": "V-9"},
        headers=b.admin,
    )
    assert r.status_code == 409
    # Another buyer may use the same code.
    invite(acx, buyer(acx), v2, vendor_code="V-9")


# -- isolation -----------------------------------------------------------------------------


def test_buyers_never_see_each_others_relationships(acx: Acx, plat: dict[str, str]) -> None:
    b1, v, rel1 = approved_relationship(acx, plat)
    b2 = buyer(acx)
    assert (
        acx.client.get(f"{API}/vendors/relationships/{rel1}", headers=b2.admin).status_code == 404
    )
    assert act(acx, b2.admin, f"vendors/relationships/{rel1}/suspend", reason="x")[0] == 404
    assert acx.client.get(f"{API}/vendors/relationships", headers=b2.admin).json() == []
    with tenant_session(org_id=b2.org_id, org_kind=OrgKind.BUYER) as db:
        assert db.scalar(text("SELECT count(*) FROM buyer_vendor_relationships")) == 0
        assert db.scalar(text("SELECT count(*) FROM vendor_relationship_history")) == 0
        # No relationship -> the full vendor profile is invisible (directory card only).
        assert (
            db.scalar(
                text("SELECT count(*) FROM vendor_profiles WHERE org_id = :o"), {"o": v.org_id}
            )
            == 0
        )
        assert not is_eligible(db, b2.org_id, v.org_id)
        # Asking about another buyer from this context is refused outright.
        with pytest.raises(NotAvailable):
            is_eligible(db, b1.org_id, v.org_id)


def test_vendor_cannot_answer_for_another_vendor(acx: Acx) -> None:
    b = buyer(acx)
    v1, v2 = register(acx), register(acx)
    rel = invite(acx, b, v1)["id"]
    assert act(acx, v2.h, f"vendors/me/relationships/{rel}/accept")[0] == 404
    assert acx.client.get(f"{API}/vendors/me/relationships", headers=v2.h).json() == []


def test_platform_never_sees_buyer_relationships(acx: Acx, plat: dict[str, str]) -> None:
    _b, _v, _rel = approved_relationship(acx, plat)
    org = acx.world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=org.id, org_kind=OrgKind.PLATFORM) as db:
        assert db.scalar(text("SELECT count(*) FROM buyer_vendor_relationships")) == 0
        assert db.scalar(text("SELECT count(*) FROM vendor_relationship_history")) == 0
    assert acx.client.get(f"{API}/vendors/relationships", headers=plat).status_code == 404


def test_vendor_cannot_change_relationship_directly(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    with tenant_session(org_id=v.org_id, org_kind=OrgKind.VENDOR) as db:
        n = db.execute(
            text("UPDATE buyer_vendor_relationships SET status = 'approved' WHERE id = :r"),
            {"r": rel},
        ).rowcount  # type: ignore[attr-defined]
    assert n == 0


# -- directory, entitlement and permissions -------------------------------------------------


def test_directory_minimal_card_and_visibility(acx: Acx, plat: dict[str, str]) -> None:
    b = buyer(acx)
    name = f"Unique Cement Works {uuid.uuid4().hex[:6]}"
    pending = register(acx, legal_name=name, product_categories=["Cement"])
    q = {"q": name.lower()}
    assert acx.client.get(f"{API}/vendors/directory", params=q, headers=b.admin).json() == []
    found = acx.client.get(
        f"{API}/vendors/directory", params={"gstin": pending.gstin}, headers=b.admin
    ).json()
    assert len(found) == 1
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
        "verification_status",
    }  # no contact details, PAN or bank data before a relationship (D12)
    assert verify(acx, plat, pending) == 200
    assert len(acx.client.get(f"{API}/vendors/directory", params=q, headers=b.admin).json()) == 1
    assert verify(acx, plat, pending, "blacklist", "fraud") == 200
    assert acx.client.get(f"{API}/vendors/directory", params=q, headers=b.admin).json() == []
    r = acx.client.post(
        f"{API}/vendors/relationships", json={"gstin": pending.gstin}, headers=b.admin
    )
    assert r.status_code == 404  # blacklisted vendors cannot be invited (BR-103)


def test_unentitled_buyer_gets_404_and_missing_permission_403(acx: Acx) -> None:
    unentitled = acx.buyer()
    assert (
        acx.client.get(f"{API}/vendors/relationships", headers=unentitled.admin).status_code == 404
    )
    b = buyer(acx)
    member_id, member = acx.member(b, "procurement_officer")  # no vendor rights by default
    assert acx.client.get(f"{API}/vendors/relationships", headers=member).status_code == 403
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, member, f"vendors/relationships/{rel}/approve")[0] == 403
    # The Super Admin can delegate view and invite (it holds them) to procurement staff.
    r = acx.client.put(
        f"{API}/access/users/{member_id}/overrides",
        json={"grant": ["vendors.view", "vendors.manage"]},
        headers=b.admin,
    )
    assert r.status_code == 204, r.text
    assert acx.client.get(f"{API}/vendors/relationships", headers=member).status_code == 200
    assert act(acx, member, f"vendors/relationships/{rel}/approve")[0] == 403
