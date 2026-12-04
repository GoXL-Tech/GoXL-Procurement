"""Organisations and buyer registration acceptance tests (Phase 1, PR 4)."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from tests.conftest import Org, World

PASSWORD = "a long enough password 1"


def random_gstin(pan: str | None = None) -> tuple[str, str]:
    letters = "".join(chr(65 + (uuid.uuid4().int >> i) % 26) for i in range(0, 25, 5))
    pan = pan or f"{letters}{uuid.uuid4().int % 10000:04d}A"
    return f"24{pan}1Z5", pan


def ticket(world: World) -> tuple[str, str]:
    email = f"buyer{uuid.uuid4().hex[:10]}@example.com"
    r = world.client.post(
        "/api/v1/auth/otp/request", json={"channel": "email", "destination": email}
    )
    assert r.status_code == 202, r.text
    code = re.search(r"\b(\d{6})\b", world.client.app.state.messaging.email.sent[-1].body).group(1)  # type: ignore[attr-defined, union-attr]
    r = world.client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": code}
    )
    return r.json()["signup_ticket"], email


def company(**over: Any) -> dict[str, Any]:
    gstin, pan = random_gstin()
    return {
        "legal_name": "Meridian Infra & Process Projects Ltd.",
        "business_model": "epc",
        "gstin": gstin.lower(),
        "pan": pan,
        "employees": 180,
        "city": "Vadodara",
        "state": "Gujarat",
        **over,
    }


def register(world: World, **over: Any) -> tuple[uuid.UUID, str, dict[str, Any]]:
    t, email = ticket(world)
    body = company(**over)
    r = world.client.post(
        "/api/v1/register/buyer",
        json={
            "signup_ticket": t,
            "full_name": "Rajiv Malhotra",
            "password": PASSWORD,
            "company": body,
        },
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["org_id"]), email, body


def as_user(
    world: World, org_id: uuid.UUID, *perms: str, kind: OrgKind = OrgKind.BUYER
) -> dict[str, str]:
    token = uuid.uuid4().hex
    world.auth.tokens[token] = Principal(uuid.uuid4(), org_id, kind, frozenset(perms))
    return {"Authorization": f"Bearer {token}"}


def platform(world: World, *perms: str) -> dict[str, str]:
    return world.user(world.org(OrgKind.PLATFORM), *perms)


# -- registration ------------------------------------------------------------------------


def test_registration_creates_pending_org_profile_settings_and_user(world: World) -> None:
    org_id, email, body = register(world)
    with owner_engine().connect() as conn:
        org = conn.execute(
            text("SELECT kind, status, name FROM organisations WHERE id = :o"), {"o": org_id}
        ).one()
        prof = conn.execute(
            text(
                "SELECT gstin, gstin_status, pan_status FROM organisation_profiles"
                " WHERE org_id = :o"
            ),
            {"o": org_id},
        ).one()
        sets = conn.execute(
            text(
                "SELECT business_model, company_size, company_size_suggested,"
                " rule_preset FROM organisation_settings WHERE org_id = :o"
            ),
            {"o": org_id},
        ).one()
        user = conn.execute(
            text("SELECT email, email_verified_at FROM users WHERE org_id = :o"), {"o": org_id}
        ).one()
        audit = (
            conn.execute(text("SELECT action FROM audit_events WHERE org_id = :o"), {"o": org_id})
            .scalars()
            .all()
        )
    assert (org.kind, org.status) == ("buyer", "pending_activation")
    assert prof.gstin == body["gstin"].upper()
    assert (prof.gstin_status, prof.pan_status) == ("not_verified", "not_verified")
    assert (sets.business_model, sets.company_size, sets.company_size_suggested) == (
        "epc",
        "medium",
        "medium",
    )
    assert sets.rule_preset is None  # rule preset is chosen separately (D16)
    assert user.email == email and user.email_verified_at is not None
    assert "organisation.registered" in audit and "identity.user_created" in audit
    r = world.client.post("/api/v1/auth/login", json={"identifier": email, "password": PASSWORD})
    assert r.status_code == 200  # can sign in while awaiting activation


def test_registration_requires_valid_unused_ticket(world: World) -> None:
    payload = {
        "signup_ticket": "x" * 43,
        "full_name": "A",
        "password": PASSWORD,
        "company": company(),
    }
    assert world.client.post("/api/v1/register/buyer", json=payload).status_code == 400
    t, _ = ticket(world)
    payload["signup_ticket"] = t
    assert world.client.post("/api/v1/register/buyer", json=payload).status_code == 201
    payload["company"] = company()
    assert world.client.post("/api/v1/register/buyer", json=payload).status_code == 400


def test_failed_registration_rolls_back_and_ticket_can_be_retried(world: World) -> None:
    t, _ = ticket(world)
    bad = {
        "signup_ticket": t,
        "full_name": "A",
        "password": PASSWORD,
        "company": company(gstin="NOTAGSTIN"),
    }
    assert world.client.post("/api/v1/register/buyer", json=bad).status_code == 422
    weak = {**bad, "company": company(), "password": "short"}
    assert world.client.post("/api/v1/register/buyer", json=weak).status_code == 422
    good = {**bad, "company": company()}
    assert world.client.post("/api/v1/register/buyer", json=good).status_code == 201


def test_duplicate_gstin_refused(world: World) -> None:
    _, _, body = register(world)
    t, _ = ticket(world)
    r = world.client.post(
        "/api/v1/register/buyer",
        json={
            "signup_ticket": t,
            "full_name": "B",
            "password": PASSWORD,
            "company": company(gstin=body["gstin"], pan=body["pan"]),
        },
    )
    assert r.status_code == 409 and "GSTIN" in r.json()["detail"]


def test_pan_must_match_gstin(world: World) -> None:
    t, _ = ticket(world)
    gstin, _ = random_gstin()
    r = world.client.post(
        "/api/v1/register/buyer",
        json={
            "signup_ticket": t,
            "full_name": "B",
            "password": PASSWORD,
            "company": company(gstin=gstin, pan="ZZZZZ9999Z"),
        },
    )
    assert r.status_code == 422 and "PAN" in r.json()["detail"]


def test_required_fields_and_unknown_fields(world: World) -> None:
    t, _ = ticket(world)
    for bad in (
        {"legal_name": "X"},
        {**company(), "business_model": "retail"},
        {**company(), "unexpected": 1},
    ):
        r = world.client.post(
            "/api/v1/register/buyer",
            json={"signup_ticket": t, "full_name": "B", "password": PASSWORD, "company": bad},
        )
        assert r.status_code == 422


@pytest.mark.parametrize(
    ("employees", "size"),
    [(0, "small"), (50, "small"), (51, "medium"), (500, "medium"), (501, "large")],
)
def test_size_suggestion(world: World, employees: int, size: str) -> None:
    r = world.client.get(f"/api/v1/register/size-suggestion?employees={employees}")
    assert r.json()["suggested"] == size


def test_chosen_company_size_overrides_suggestion(world: World) -> None:
    org_id, _, _ = register(world, employees=10, company_size="large")
    with owner_engine().connect() as conn:
        row = conn.execute(
            text(
                "SELECT company_size, company_size_suggested FROM"
                " organisation_settings WHERE org_id = :o"
            ),
            {"o": org_id},
        ).one()
    assert (row.company_size, row.company_size_suggested) == ("large", "small")


# -- activation and capabilities ---------------------------------------------------------

BOOTSTRAP = ("organisations.manage", "access.assign_initial_admin")


def registrant(world: World, org_id: uuid.UUID, admin: dict[str, str]) -> str:
    users = world.client.get(f"/api/v1/platform/organisations/{org_id}/users", headers=admin)
    assert users.status_code == 200, users.text
    return str(users.json()[0]["user_id"])


def activate(world: World, org_id: uuid.UUID) -> None:
    admin = platform(world, *BOOTSTRAP)
    r = world.client.post(
        f"/api/v1/platform/organisations/{org_id}/activate",
        json={"initial_super_admin_user_id": registrant(world, org_id, admin)},
        headers=admin,
    )
    assert r.status_code == 200, r.text


def test_new_workspace_has_nothing_until_activated_and_entitled(world: World) -> None:
    org_id, _, _ = register(world)
    h = as_user(world, org_id)
    world.entitle(Org(org_id, OrgKind.BUYER), "refmod.basic")
    assert world.client.get("/api/v1/refmod/items", headers=h).status_code == 404
    activate(world, org_id)
    assert world.client.get("/api/v1/refmod/items", headers=h).status_code == 200


def test_activated_without_package_has_nothing(world: World) -> None:
    org_id, _, _ = register(world)
    activate(world, org_id)
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM organisations WHERE id = :o"), {"o": org_id}
            ).scalar_one()
            == "active"
        )
    caps = world.client.get("/api/v1/me/capabilities", headers=as_user(world, org_id)).json()
    assert caps["capabilities"] == []


def test_status_lifecycle_permissions_and_audit(world: World) -> None:
    org_id, _, _ = register(world)
    url = f"/api/v1/platform/organisations/{org_id}"
    admin = platform(world, *BOOTSTRAP)
    body = {"initial_super_admin_user_id": registrant(world, org_id, admin)}
    tenant = as_user(world, org_id, *BOOTSTRAP)
    assert world.client.post(f"{url}/activate", json=body, headers=tenant).status_code == 404
    assert (
        world.client.post(f"{url}/activate", json=body, headers=platform(world)).status_code == 403
    )
    assert world.client.post(f"{url}/suspend", json={}, headers=admin).status_code == 409
    assert world.client.post(f"{url}/activate", json=body, headers=admin).status_code == 200
    assert world.client.post(f"{url}/activate", json=body, headers=admin).status_code == 409
    world.entitle(Org(org_id, OrgKind.BUYER), "refmod.basic")
    h = as_user(world, org_id)
    r = world.client.post(f"{url}/suspend", json={"reason": "non-payment"}, headers=admin)
    assert r.status_code == 200
    assert world.client.get("/api/v1/refmod/items", headers=h).status_code == 404
    assert world.client.post(f"{url}/reinstate", json={}, headers=admin).status_code == 200
    assert world.client.get("/api/v1/refmod/items", headers=h).status_code == 200
    with owner_engine().connect() as conn:
        actions = (
            conn.execute(
                text("SELECT action FROM audit_events WHERE org_id = :o ORDER BY id"), {"o": org_id}
            )
            .scalars()
            .all()
        )
    assert [
        a
        for a in actions
        if a.startswith(("organisation.", "access.")) and a != "organisation.registered"
    ] == [
        "access.initial_super_admin_assigned",
        "organisation.activated",
        "organisation.suspended",
        "organisation.reinstated",
    ]


def test_platform_cannot_change_platform_org_or_unknown_org(world: World) -> None:
    admin = platform(world, "organisations.manage")
    plat = world.org(OrgKind.PLATFORM, status="active")
    for target in (plat.id, uuid.uuid4()):
        r = world.client.post(
            f"/api/v1/platform/organisations/{target}/suspend", json={}, headers=admin
        )
        assert r.status_code == 404


def test_platform_lists_pending_with_identity(world: World) -> None:
    org_id, _, body = register(world)
    rows = world.client.get(
        "/api/v1/platform/organisations?status=pending_activation",
        headers=platform(world, "organisations.manage"),
    ).json()
    row = next(r for r in rows if r["id"] == str(org_id))
    assert row["gstin"] == body["gstin"].upper() and row["gstin_status"] == "not_verified"


# -- rule presets and business models ----------------------------------------------------

PRESETS = {
    "simple": (2, "warn", 200),
    "small_business": (2, "warn", 500),
    "mid_size": (3, "block", 200),
    "large_enterprise": (3, "block", 100),
}


@pytest.mark.parametrize("code", sorted(PRESETS))
def test_rule_preset_applies_documented_values_and_leaves_size(world: World, code: str) -> None:
    org_id, _, _ = register(world, employees=10)  # suggested size: small
    h = as_user(world, org_id, "organisations.configure")
    r = world.client.post("/api/v1/organisation/rule-preset", json={"code": code}, headers=h)
    assert r.status_code == 200, r.text
    org = r.json()
    assert (org["min_quotations"], org["stock_guard"], org["match_tolerance_bp"]) == PRESETS[code]
    assert org["rule_preset"] == code and org["company_size"] == "small"


def test_rules_editable_after_preset(world: World) -> None:
    org_id, _, _ = register(world)
    h = as_user(world, org_id, "organisations.configure")
    world.client.post("/api/v1/organisation/rule-preset", json={"code": "simple"}, headers=h)
    r = world.client.patch(
        "/api/v1/organisation/rules",
        json={"min_quotations": 4, "match_tolerance_bp": 150},
        headers=h,
    )
    assert (r.json()["min_quotations"], r.json()["match_tolerance_bp"]) == (4, 150)
    bad = world.client.patch("/api/v1/organisation/rules", json={"stock_guard": "maybe"}, headers=h)
    assert bad.status_code == 422


def test_configuration_needs_permission_and_buyer_org(world: World) -> None:
    org_id, _, _ = register(world)
    r = world.client.post(
        "/api/v1/organisation/rule-preset", json={"code": "simple"}, headers=as_user(world, org_id)
    )
    assert r.status_code == 403
    vendor = world.org(OrgKind.VENDOR)
    r = world.client.get(
        "/api/v1/organisation",
        headers=as_user(world, vendor.id, "organisations.configure", kind=OrgKind.VENDOR),
    )
    assert r.status_code == 404


def test_seeded_business_models_hold_only_documented_differences(world: World) -> None:
    with owner_engine().connect() as conn:
        rows = {
            r.code: r
            for r in conn.execute(
                text("SELECT code, hidden_modules, terminology FROM business_model_profiles")
            )
        }
    assert set(rows) == {"epc", "civil", "manufacturer", "general_contractor"}
    assert set(rows["general_contractor"].hidden_modules) == {"market_intelligence", "negotiation"}
    assert rows["manufacturer"].terminology == {"tender_project_plan": "Capex Approval and Plan"}
    assert rows["civil"].terminology == {} and rows["civil"].hidden_modules == []


def test_business_model_profile_hides_modules_through_entitlement_guard(world: World) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO business_model_profiles (code, name, description,"
                " hidden_modules) VALUES ('test_hides_refmod', 't', 't', '{refmod}')"
                " ON CONFLICT DO NOTHING"
            )
        )
    org_id, _, _ = register(world)
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE organisations SET status = 'active' WHERE id = :o"), {"o": org_id}
        )
        conn.execute(
            text(
                "UPDATE organisation_settings SET business_model = 'test_hides_refmod'"
                " WHERE org_id = :o"
            ),
            {"o": org_id},
        )
    org = Org(org_id, OrgKind.BUYER)
    world.entitle(org, "refmod.basic", "refdep.basic")
    h = as_user(world, org_id, "organisations.configure")
    assert world.client.get("/api/v1/refmod/items", headers=h).status_code == 404
    assert world.client.get("/api/v1/refdep/summary", headers=h).status_code == 404  # dependant
    world.client.patch("/api/v1/organisation/rules", json={"business_model": "epc"}, headers=h)
    assert world.client.get("/api/v1/refmod/items", headers=h).status_code == 200


# -- isolation ---------------------------------------------------------------------------


def test_tenant_cannot_read_other_profiles_or_settings(world: World) -> None:
    register(world)  # another tenant with data
    b, _, _ = register(world)
    with tenant_session(org_id=b, org_kind=OrgKind.BUYER) as db:
        for table in ("organisation_profiles", "organisation_settings"):
            ids = db.execute(text(f"SELECT org_id FROM {table}")).scalars().all()  # noqa: S608
            assert ids == [b]
    r = world.client.get("/api/v1/organisation", headers=as_user(world, b))
    assert r.json()["id"] == str(b)


def test_platform_reads_profile_but_not_settings_and_cannot_edit(world: World) -> None:
    org_id, _, _ = register(world)
    plat = world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=plat.id, org_kind=OrgKind.PLATFORM) as db:
        assert (
            db.execute(
                text("SELECT count(*) FROM organisation_profiles WHERE org_id = :o"), {"o": org_id}
            ).scalar_one()
            == 1
        )
        assert (
            db.execute(
                text("SELECT count(*) FROM organisation_settings WHERE org_id = :o"), {"o": org_id}
            ).scalar_one()
            == 0
        )
        changed = db.execute(
            text("UPDATE organisation_profiles SET city = 'x' WHERE org_id = :o"), {"o": org_id}
        ).rowcount  # type: ignore[attr-defined]
    assert changed == 0


def test_register_function_cannot_create_platform_or_active_orgs(world: World) -> None:
    with (
        pytest.raises(DBAPIError, match="only buyer or vendor"),
        tenant_session(org_id=None, org_kind=None) as db,
    ):
        db.execute(text("SELECT organisations_register(:i, 'platform', 'x')"), {"i": uuid.uuid4()})
    oid = uuid.uuid4()
    with tenant_session(org_id=None, org_kind=None) as db:
        db.execute(text("SELECT organisations_register(:i, 'buyer', 'x')"), {"i": oid})
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM organisations WHERE id = :o"), {"o": oid}
            ).scalar_one()
            == "pending_activation"
        )


def test_the_stock_guard_can_be_turned_off(world: World) -> None:
    """The reference offers off / warn / block (screen 3); only warn and block could be
    stored, so a company could not actually turn the guard off."""
    org_id, _, _ = register(world)
    h = as_user(world, org_id, "organisations.configure")

    for value in ("block", "warn", "off"):
        saved = world.client.patch(
            "/api/v1/organisation/rules", json={"stock_guard": value}, headers=h
        )
        assert saved.status_code == 200, saved.text
        assert world.client.get("/api/v1/organisation", headers=h).json()["stock_guard"] == value


def test_the_capex_justification_rule_is_stored(world: World) -> None:
    """ "A requisition above the department's CAPEX allocation needs a written reason" is a
    preset rule (approval-matrix §3) that nothing stored. Off until it is turned on."""
    org_id, _, _ = register(world)
    h = as_user(world, org_id, "organisations.configure")
    read = world.client.get("/api/v1/organisation", headers=h).json()
    assert read["capex_justification_required"] is False

    world.client.patch(
        "/api/v1/organisation/rules", json={"capex_justification_required": True}, headers=h
    )

    after = world.client.get("/api/v1/organisation", headers=h).json()
    assert after["capex_justification_required"] is True
