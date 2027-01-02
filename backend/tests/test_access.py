"""Access control and initial Super Admin bootstrap (Phase 1, PR 5).

Uses real sessions and the real permission resolver (no test token authenticator).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from tests.access_harness import Acx, put, super_admin_permissions
from tests.conftest import Org

# -- initial Super Admin bootstrap --------------------------------------------------------


def test_registration_grants_nothing(acx: Acx) -> None:
    org_id, _, email = acx.pending_buyer()
    h = acx.login(email)
    assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 403
    with tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db:
        assert db.execute(text("SELECT count(*) FROM user_roles")).scalar_one() == 0


def test_activation_requires_initial_super_admin(acx: Acx) -> None:
    org_id, _, _ = acx.pending_buyer()
    r = acx.client.post(
        f"/api/v1/platform/organisations/{org_id}/activate", json={}, headers=acx.platform_admin()
    )
    assert r.status_code == 422 and acx.status(org_id) == "pending_activation"


def test_initial_admin_must_be_eligible_and_activation_is_atomic(acx: Acx) -> None:
    org_id, _, _ = acx.pending_buyer()
    _, other_user, _ = acx.pending_buyer()
    unverified, _ = acx.user(org_id, verified=False)
    disabled, _ = acx.user(org_id)
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": disabled})
    platform = acx.platform_admin()
    for candidate in (other_user, unverified, disabled, uuid.uuid4()):
        assert acx.activate(org_id, candidate, platform) == 409
        assert acx.status(org_id) == "pending_activation"
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM user_roles WHERE org_id = :o"), {"o": org_id}
            ).scalar_one()
            == 0
        )


def test_activation_appoints_super_admin_and_audits(acx: Acx) -> None:
    b = acx.buyer()
    assert acx.status(b.org_id) == "active"
    assert set(acx.perms(b, b.admin_id)) == super_admin_permissions()
    actions = [a for a, _ in acx.audit(b.org_id)]
    assert actions.index("access.initial_super_admin_assigned") < actions.index(
        "organisation.activated"
    )


def test_platform_cannot_appoint_a_second_super_admin(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.user(b.org_id)
    assert acx.activate(b.org_id, second) == 409  # already active
    plat = acx.world.org(OrgKind.PLATFORM)
    with (
        pytest.raises(DBAPIError, match="already has a Super Admin"),
        tenant_session(org_id=plat.id, org_kind=OrgKind.PLATFORM) as db,
    ):
        db.execute(
            text("SELECT access_assign_initial_super_admin(:o, :u, :a)"),
            {"o": b.org_id, "u": second, "a": uuid.uuid4()},
        )


def test_bootstrap_function_refuses_tenant_context(acx: Acx) -> None:
    org_id, uid, _ = acx.pending_buyer()
    with (
        pytest.raises(DBAPIError, match="only be assigned by the platform"),
        tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db,
    ):
        db.execute(
            text("SELECT access_assign_initial_super_admin(:o, :u, :u)"), {"o": org_id, "u": uid}
        )


def test_bootstrap_endpoints_need_both_platform_permissions(acx: Acx) -> None:
    org_id, uid, _ = acx.pending_buyer()
    plat = acx.world.org(OrgKind.PLATFORM)
    pid, email = acx.user(plat.id, kind=OrgKind.PLATFORM)
    with owner_engine().begin() as conn:  # holds organisations.manage only
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id,"
                " permission_id, effect) VALUES (:o, :u, 'organisations.manage',"
                " 'grant')"
            ),
            {"o": plat.id, "u": pid},
        )
    assert acx.activate(org_id, uid, acx.login(email)) == 403


# -- an active organisation always keeps a Super Admin ------------------------------------


def test_non_super_admin_manager_cannot_remove_a_super_admin(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    with owner_engine().begin() as conn:
        for p in ("access.manage", "organisations.configure"):
            conn.execute(
                text(
                    "INSERT INTO user_permission_overrides (org_id, user_id,"
                    " permission_id, effect) VALUES (:o, :u, :p, 'grant')"
                ),
                {"o": b.org_id, "u": manager, "p": p},
            )
    r = acx.client.put(f"/api/v1/access/users/{b.admin_id}/roles", json={"roles": []}, headers=mh)
    assert r.status_code == 403 and "only a Super Admin" in r.text


def test_database_refuses_removing_last_super_admin_even_as_owner(acx: Acx) -> None:
    b = acx.buyer()
    with (
        pytest.raises(DBAPIError, match="must keep at least one active Super Admin"),
        owner_engine().begin() as conn,
    ):
        conn.execute(text("DELETE FROM user_roles WHERE org_id = :o"), {"o": b.org_id})


def test_concurrent_removal_of_both_super_admins_is_refused(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.member(b, "super_admin")
    c1, c2 = owner_engine().connect(), owner_engine().connect()
    t1, t2 = c1.begin(), c2.begin()
    try:
        c1.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": b.admin_id})
        c2.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": second})
        t1.commit()
        with pytest.raises(DBAPIError, match="must keep at least one active Super Admin"):
            t2.commit()
    finally:
        c1.close()
        c2.close()
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM user_roles WHERE org_id = :o"
                    " AND role_code = 'super_admin'"
                ),
                {"o": b.org_id},
            ).scalar_one()
            == 1
        )


# -- isolation ------------------------------------------------------------------------------


def test_platform_admin_cannot_access_buyer_private_data(acx: Acx) -> None:
    b = acx.buyer()
    member, _ = acx.member(b)
    platform = acx.platform_admin()
    for path in (
        "/api/v1/access/roles",
        f"/api/v1/access/users/{member}/permissions",
        "/api/v1/organisation",
    ):
        assert acx.client.get(path, headers=platform).status_code == 404
    assert (
        acx.client.put(
            f"/api/v1/access/users/{member}/roles", json={"roles": ["ceo"]}, headers=platform
        ).status_code
        == 404
    )
    plat = acx.world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=plat.id, org_kind=OrgKind.PLATFORM) as db:
        for table in ("user_roles", "user_permission_overrides", "user_scopes", "users"):
            n = db.execute(
                text(f"SELECT count(*) FROM {table} WHERE org_id = :o"),  # noqa: S608
                {"o": b.org_id},
            ).scalar_one()
            assert n == 0


def test_super_admin_cannot_reach_another_organisation(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    target, _ = acx.member(b)
    assert (
        acx.client.get(f"/api/v1/access/users/{target}/permissions", headers=a.admin).status_code
        == 404
    )
    assert put(acx, a.admin, f"users/{target}/roles", {"roles": ["ceo"]}) == 404
    assert put(acx, a.admin, f"users/{target}/overrides", {"grant": [], "deny": []}) == 404
    assert put(acx, a.admin, f"users/{b.admin_id}/scopes", {"scopes": []}) == 404


def test_vendor_cannot_reach_buyer_administration(acx: Acx) -> None:
    vendor = acx.world.org(OrgKind.VENDOR, status="active")
    vid, email = acx.user(vendor.id, kind=OrgKind.VENDOR)
    with owner_engine().begin() as conn:  # even with the permission forced in
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                " effect) VALUES (:o, :u, 'access.manage', 'grant')"
            ),
            {"o": vendor.id, "u": vid},
        )
    h = acx.login(email)
    assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 404
    assert acx.client.get("/api/v1/organisation", headers=h).status_code == 404


# -- deny by default, overrides, defaults, inheritance -----------------------------------


# Each role's everyday rights, written out again here from role-screen-access.md and the
# approved design's role table, so that a migration cannot widen a role unnoticed.
_CEO, _PM, _PO, _PRJ = "ceo", "procurement_manager", "procurement_officer", "project_manager"
_EIC, _EH, _EO = "engineer_in_charge", "engineering_head", "engineering_officer"
_DH, _AF, _SM, _SI = "department_head", "accounts_finance", "store_manager", "store_in_charge"
_ALL = (_CEO, _PM, _PO, _PRJ, _EIC, _EH, _EO, _DH, _AF, _SM, _SI)
_SITE = (_PRJ, _EIC, _EH, _EO, _DH)
_WHOLE = (_CEO, _PM, _PO, _EH, _EO, _AF)  # who sees every project
EVERYDAY = {
    "projects.view": _ALL,
    "projects.view_all": _WHOLE,
    "materials.view": (_PM, _PO, *_SITE, _SM),
    "services.view": (_PM, _PO, *_SITE),
    "requisitions.view": (_CEO, _PM, _PO, *_SITE, _AF, _SM),
    "requisitions.view_all": _WHOLE,
    "requisitions.raise": (*_SITE, _SM),
    "rfq.view": (_CEO, _PM, _PO, _AF, _PRJ),
    "rfq.view_all": (_CEO, _PM, _PO, _AF),
    "rfq.create": (_PM, _PO, _PRJ),
    "rfq.release": (_PM,),
    "quotations.view": (_PM, _PO, _EIC, _EH),
    "quotations.view_all": (_PM, _PO, _EH),
    "quotations.award": (_PM,),
    "purchase_orders.view": _ALL,
    "purchase_orders.view_all": _WHOLE,
    "purchase_orders.cancel": (_PM,),
    "purchase_orders.record": (_PM, _PO, _PRJ),
    "purchase_orders.terms": (_PM,),
    "costing.view": (_PM, _PRJ, _EH, _CEO, _AF),
    "costing.manage": (_PM, _PRJ, _EH),
    "costing.rules.view": (_PM, _PRJ, _EH, _PO, _EIC, _SM, _SI),
    "costing.rules.decide": (_PM, _PRJ, _EH),
    "costing.revisions.view": (_PM, _PRJ, _EH, _EIC, _CEO),
    "costing.revisions.raise": (_PM, _PRJ, _EH, _EIC),
    "costing.revisions.approve": (_PM, _PRJ, _EH, _CEO),
    "client_billing.view": (_PM, _PRJ, _EIC, _CEO, _AF),
    "client_billing.manage": (_PM, _PRJ, _EIC, _AF),
    "schedule.view": (_PRJ, _EH, _PM, _PO, _EIC, _EO, _CEO),
    "schedule.manage": (_PRJ, _EH, _PM),
}


def everyday(role: str) -> set[str]:
    return {p for p, roles in EVERYDAY.items() if role in roles}


def test_deny_by_default(acx: Acx) -> None:
    b = acx.buyer()
    with owner_engine().connect() as conn:
        defaults = {
            (r.role_code, r.permission_id)
            for r in conn.execute(
                text("SELECT role_code, permission_id FROM role_default_permissions")
            )
        }
    assert defaults == {(role, p) for p, roles in EVERYDAY.items() for role in roles} | {
        ("platform_administrator", "organisations.manage"),
        ("platform_administrator", "entitlements.manage"),
        ("platform_administrator", "market_rates.publish"),
        ("procurement_manager", "market_rates.view"),
        ("procurement_manager", "market_rates.manage"),  # founder MR-1, 10 Dec 2026
        ("ceo", "market_rates.view"),  # founder MR-2, 10 Dec 2026
        ("procurement_officer", "market_rates.view"),
        ("ceo", "negotiation.view"),  # role-screen-access.md, 25 Dec 2026
        ("accounts_finance", "negotiation.view"),  # role-screen-access.md, 25 Dec 2026
        ("engineering_head", "negotiation.approve_technical"),  # role-screen-access.md, 25 Dec 2026
        ("engineering_head", "negotiation.view"),  # role-screen-access.md, 25 Dec 2026
        ("procurement_officer", "negotiation.propose"),  # role-screen-access.md, 25 Dec 2026
        ("procurement_officer", "negotiation.view"),  # role-screen-access.md, 25 Dec 2026
        (
            "procurement_manager",
            "negotiation.approve_commercial",
        ),  # role-screen-access.md, 25 Dec 2026
        ("procurement_manager", "negotiation.propose"),  # role-screen-access.md, 25 Dec 2026
        ("procurement_manager", "negotiation.run"),  # role-screen-access.md, 25 Dec 2026
        ("procurement_manager", "negotiation.view"),  # role-screen-access.md, 25 Dec 2026
        # AI Procurement Planner (acc_0024, role-screen-access.md). `manage` has no row
        # in the action table and is a reading - see the migration and the register.
        ("ceo", "planner.view"),
        ("procurement_manager", "planner.view"),
        ("procurement_manager", "planner.notify"),
        ("procurement_officer", "planner.view"),
        ("procurement_officer", "planner.notify"),
        ("project_manager", "planner.view"),
        ("project_manager", "planner.manage"),
        ("project_manager", "planner.notify"),
        ("engineer_in_charge", "planner.view"),
        ("engineer_in_charge", "planner.manage"),
        ("engineering_head", "planner.view"),
        ("engineering_head", "planner.manage"),
        ("engineering_officer", "planner.view"),
        ("engineering_officer", "planner.manage"),
        ("department_head", "planner.view"),
        ("department_head", "planner.manage"),
        # AI Procurement Assistant (acc_0025, role-screen-access.md)
        *{
            (r, "procurement_assistant.use")
            for r in (
                "project_manager",
                "procurement_officer",
                "procurement_manager",
                "engineer_in_charge",
                "engineering_head",
                "accounts_finance",
                "store_manager",
                "store_in_charge",
            )
        },
        ("procurement_manager", "receiving.view"),
        ("procurement_manager", "receiving.record"),
        ("procurement_officer", "receiving.view"),
        ("procurement_officer", "receiving.record"),
        ("project_manager", "receiving.view"),
        ("project_manager", "receiving.confirm"),
        ("engineer_in_charge", "receiving.view"),
        ("engineer_in_charge", "receiving.record"),
        ("engineer_in_charge", "receiving.confirm"),
        ("engineering_head", "receiving.view"),
        ("engineering_head", "receiving.record"),
        ("engineering_head", "receiving.confirm"),
        ("engineering_officer", "receiving.record"),
        ("department_head", "receiving.record"),
        ("store_manager", "receiving.view"),
        ("store_manager", "receiving.record"),
        ("store_in_charge", "receiving.view"),
        ("store_in_charge", "receiving.record"),
        ("platform_administrator", "access.assign_initial_admin"),
        ("super_admin", "organisations.configure"),
        ("super_admin", "access.manage"),
        # vendors module (PR 7). Super Admin now holds every company permission by rule
        # (founder decision 25 Nov 2026); these rows from acc_0003 are kept and redundant.
        ("super_admin", "vendors.view"),
        ("super_admin", "vendors.manage"),
        ("super_admin", "vendors.relationship.approve"),
        ("vendor", "vendors.profile.manage"),
        ("accounts_finance", "vendors.bank.view"),  # ADR-0004: finance sees bank details
        ("vendor_admin", "vendors.team.manage"),  # several users per vendor company
        # role-screen-access.md (prototype PERM, adopted 30 Nov 2026): Vendor Management
        ("procurement_manager", "vendors.view"),
        ("procurement_manager", "vendors.relationship.check"),  # founder V6, 10 Dec 2026
        ("procurement_officer", "vendors.view"),
        ("procurement_manager", "notifications.send"),
        ("procurement_officer", "notifications.send"),
        ("project_manager", "notifications.send"),
        ("accounts_finance", "notifications.send"),
        # Party Ledger (acc_0008, prototype PERM "ledger" and ACT "pay")
        ("procurement_manager", "payables.view"),
        ("procurement_officer", "payables.view"),
        ("accounts_finance", "payables.view"),
        ("ceo", "payables.view"),
        ("accounts_finance", "payables.pay"),
        ("accounts_finance", "payables.manage"),
        # GST Verification (acc_0010, prototype PERM "gst")
        ("procurement_manager", "payables.gst.view"),
        ("accounts_finance", "payables.gst.view"),
        ("ceo", "payables.gst.view"),
        # Past Data & Forecast (acc_0012, prototype PERM "history"; import is Super Admin only)
        *{
            (r, "reporting.view")
            for r in ("ceo", "procurement_manager", "procurement_officer", "accounts_finance")
        },
        # Analytics & Reports (acc_0019, role-screen-access.md row "Analytics & Reports")
        *{
            (r, "reporting.reports.view")
            for r in ("ceo", "procurement_manager", "accounts_finance")
        },
        # Service Orders (acc_0009, prototype PERM "services", ACT svc_create / svc_cert /
        # svc_approve)
        *{
            (r, "service_orders.view")
            for r in (
                "ceo",
                "procurement_manager",
                "procurement_officer",
                "project_manager",
                "engineer_in_charge",
                "engineering_head",
                "accounts_finance",
            )
        },
        *{
            (r, "service_orders.create")
            for r in ("procurement_manager", "procurement_officer", "project_manager")
        },
        *{
            (r, "service_orders.certify")
            for r in (
                "procurement_manager",
                "engineering_head",
                "project_manager",
                "engineer_in_charge",
            )
        },
        ("engineering_head", "service_orders.approve"),
        ("project_manager", "service_orders.approve"),
        # Inventory & Assets (acc_0013, role-screen-access.md screen and action tables)
        *{
            (r, "inventory.view")
            for r in (
                "ceo",
                "procurement_manager",
                "procurement_officer",
                "project_manager",
                "engineer_in_charge",
                "engineering_head",
                "accounts_finance",
                "store_manager",
                "store_in_charge",
            )
        },
        *{
            (r, "inventory.stock.move")
            for r in ("project_manager", "engineer_in_charge", "store_manager")
        },
        ("project_manager", "inventory.assets.manage"),
        ("store_manager", "inventory.assets.manage"),
        # Tender & Project Plan (acc_0014, role-screen-access.md screen table). Review goes
        # to the same roles on the founder's instruction: the action table has no row for it.
        *{
            (r, p)
            for r in (
                "ceo",
                "procurement_manager",
                "project_manager",
                "engineer_in_charge",
                "engineering_head",
                "engineering_officer",
                "department_head",
            )
            for p in ("capex.tender.view",)
        },
        # Who works on a tender besides the Super Admin (acc_0030).
        ("project_manager", "capex.tender.contribute"),
        ("procurement_manager", "capex.tender.contribute"),
        ("engineering_head", "capex.tender.contribute"),
        # Dashboard and CEO Summary (acc_0017, role-screen-access.md screen table). The CEO
        # has no Dashboard tick; the Super Admin needs no row.
        *{
            (r, "analytics.dashboard.view")
            for r in (
                "procurement_manager",
                "procurement_officer",
                "project_manager",
                "engineer_in_charge",
                "engineering_head",
                "engineering_officer",
                "department_head",
                "accounts_finance",
            )
        },
        ("ceo", "analytics.ceo_summary.view"),
        ("ceo", "invoices.view"),
        ("procurement_manager", "invoices.view"),
        ("procurement_officer", "invoices.view"),
        ("project_manager", "invoices.view"),
        ("engineer_in_charge", "invoices.view"),
        ("engineering_head", "invoices.view"),
        ("engineering_officer", "invoices.view"),
        ("department_head", "invoices.view"),
        ("accounts_finance", "invoices.view"),
        ("store_manager", "invoices.view"),
        ("accounts_finance", "invoices.verify"),
        # Bulk Orders & Call-offs (acc_0020)
        *{
            (r, "bulk_orders.view")
            for r in (
                "ceo",
                "procurement_manager",
                "procurement_officer",
                "project_manager",
                "engineer_in_charge",
                "engineering_head",
                "engineering_officer",
                "department_head",
            )
        },
        # founder PO-2, 11 Dec 2026
        *{(r, "purchase_orders.close") for r in ("project_manager", "procurement_manager")},
        *{(r, "bulk_orders.create") for r in ("procurement_manager",)},
        *{(r, "bulk_orders.allocate") for r in ("procurement_manager", "procurement_officer")},
        *{
            (r, "bulk_orders.release")
            for r in (
                "procurement_manager",
                "procurement_officer",
                "project_manager",
                "engineer_in_charge",
                "engineering_head",
                "department_head",
            )
        },
    }
    nobody, h = acx.member(b)
    assert acx.perms(b, nobody) == []
    roles = acx.client.get("/api/v1/access/roles", headers=b.admin).json()
    documented = {
        "accounts_finance": [
            "analytics.dashboard.view",
            "inventory.view",
            "invoices.verify",
            "invoices.view",
            "negotiation.view",
            "notifications.send",
            "payables.gst.view",
            "payables.manage",
            "payables.pay",
            "payables.view",
            "procurement_assistant.use",
            "reporting.reports.view",
            "reporting.view",
            "service_orders.view",
            "vendors.bank.view",
        ],
        "ceo": [
            "analytics.ceo_summary.view",
            "bulk_orders.view",
            "capex.tender.view",
            "inventory.view",
            "invoices.view",
            "market_rates.view",
            "negotiation.view",
            "payables.gst.view",
            "payables.view",
            "planner.view",
            "reporting.reports.view",
            "reporting.view",
            "service_orders.view",
        ],
        "department_head": [
            "analytics.dashboard.view",
            "bulk_orders.release",
            "bulk_orders.view",
            "capex.tender.view",
            "invoices.view",
            "planner.manage",
            "planner.view",
            "receiving.record",
        ],
        "engineer_in_charge": [
            "analytics.dashboard.view",
            "bulk_orders.release",
            "bulk_orders.view",
            "capex.tender.view",
            "inventory.stock.move",
            "inventory.view",
            "invoices.view",
            "planner.manage",
            "planner.view",
            "procurement_assistant.use",
            "receiving.confirm",
            "receiving.record",
            "receiving.view",
            "service_orders.certify",
            "service_orders.view",
        ],
        "engineering_head": [
            "analytics.dashboard.view",
            "bulk_orders.release",
            "bulk_orders.view",
            "capex.tender.contribute",
            "capex.tender.view",
            "inventory.view",
            "invoices.view",
            "negotiation.approve_technical",
            "negotiation.view",
            "planner.manage",
            "planner.view",
            "procurement_assistant.use",
            "receiving.confirm",
            "receiving.record",
            "receiving.view",
            "service_orders.approve",
            "service_orders.certify",
            "service_orders.view",
        ],
        "engineering_officer": [
            "analytics.dashboard.view",
            "bulk_orders.view",
            "capex.tender.view",
            "invoices.view",
            "planner.manage",
            "planner.view",
            "receiving.record",
        ],
        "procurement_manager": [
            "analytics.dashboard.view",
            "bulk_orders.allocate",
            "bulk_orders.create",
            "bulk_orders.release",
            "bulk_orders.view",
            "capex.tender.contribute",
            "capex.tender.view",
            "inventory.view",
            "invoices.view",
            "market_rates.manage",
            "market_rates.view",
            "negotiation.approve_commercial",
            "negotiation.propose",
            "negotiation.run",
            "negotiation.view",
            "notifications.send",
            "payables.gst.view",
            "payables.view",
            "planner.notify",
            "planner.view",
            "procurement_assistant.use",
            "purchase_orders.close",
            "receiving.record",
            "receiving.view",
            "reporting.reports.view",
            "reporting.view",
            "service_orders.certify",
            "service_orders.create",
            "service_orders.view",
            "vendors.relationship.check",
            "vendors.view",
        ],
        "procurement_officer": [
            "analytics.dashboard.view",
            "bulk_orders.allocate",
            "bulk_orders.release",
            "bulk_orders.view",
            "inventory.view",
            "invoices.view",
            "market_rates.view",
            "negotiation.propose",
            "negotiation.view",
            "notifications.send",
            "payables.view",
            "planner.notify",
            "planner.view",
            "procurement_assistant.use",
            "receiving.record",
            "receiving.view",
            "reporting.view",
            "service_orders.create",
            "service_orders.view",
            "vendors.view",
        ],
        "project_manager": [
            "analytics.dashboard.view",
            "bulk_orders.release",
            "bulk_orders.view",
            "capex.tender.contribute",
            "capex.tender.view",
            "inventory.assets.manage",
            "inventory.stock.move",
            "inventory.view",
            "invoices.view",
            "notifications.send",
            "planner.manage",
            "planner.notify",
            "planner.view",
            "procurement_assistant.use",
            "purchase_orders.close",
            "receiving.confirm",
            "receiving.view",
            "service_orders.approve",
            "service_orders.certify",
            "service_orders.create",
            "service_orders.view",
        ],
        "store_in_charge": [
            "inventory.view",
            "procurement_assistant.use",
            "receiving.record",
            "receiving.view",
        ],
        "store_manager": [
            "inventory.assets.manage",
            "inventory.stock.move",
            "inventory.view",
            "invoices.view",
            "procurement_assistant.use",
            "receiving.record",
            "receiving.view",
        ],
    }
    for role in roles:
        if role["code"] != "super_admin":
            own = everyday(role["code"]) | set(documented.get(role["code"], []))
            assert role["default_permissions"] == sorted(own), role["code"]
    everyone, _ = acx.member(b, *(r["code"] for r in roles if r["code"] != "super_admin"))
    assert set(acx.perms(b, everyone)) == EVERYDAY.keys() | {
        "analytics.ceo_summary.view",
        "analytics.dashboard.view",
        "bulk_orders.allocate",
        "bulk_orders.create",
        "bulk_orders.release",
        "bulk_orders.view",
        "capex.tender.contribute",
        "capex.tender.view",
        "inventory.assets.manage",
        "inventory.stock.move",
        "inventory.view",
        "invoices.verify",
        "invoices.view",
        "market_rates.manage",
        "market_rates.view",
        "negotiation.approve_commercial",
        "negotiation.approve_technical",
        "negotiation.propose",
        "negotiation.run",
        "negotiation.view",
        "notifications.send",
        "payables.gst.view",
        "payables.manage",
        "payables.pay",
        "payables.view",
        "planner.manage",
        "planner.notify",
        "planner.view",
        "procurement_assistant.use",
        "purchase_orders.close",
        "receiving.confirm",
        "receiving.record",
        "receiving.view",
        "reporting.reports.view",
        "reporting.view",
        "service_orders.approve",
        "service_orders.certify",
        "service_orders.create",
        "service_orders.view",
        "vendors.bank.view",
        "vendors.relationship.check",
        "vendors.view",
    }
    assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 403


def test_overrides_grant_and_deny_wins(acx: Acx) -> None:
    b = acx.buyer()
    user, h = acx.member(b)
    assert (
        put(acx, b.admin, f"users/{user}/overrides", {"grant": ["organisations.configure"]}) == 204
    )
    r = acx.client.patch("/api/v1/organisation/rules", json={"min_quotations": 3}, headers=h)
    assert r.status_code == 200
    second_admin, h2 = acx.member(b, "super_admin")
    assert "access.manage" in acx.perms(b, second_admin)
    assert put(acx, b.admin, f"users/{second_admin}/overrides", {"deny": ["access.manage"]}) == 204
    assert "access.manage" not in acx.perms(b, second_admin)
    assert acx.client.get("/api/v1/access/roles", headers=h2).status_code == 403


PROCUREMENT_MANAGER = everyday(_PM) | {
    "analytics.dashboard.view",
    "bulk_orders.allocate",
    "bulk_orders.create",
    "bulk_orders.release",
    "bulk_orders.view",
    "capex.tender.contribute",
    "capex.tender.view",
    "inventory.view",
    "invoices.view",
    "market_rates.manage",
    "market_rates.view",
    "negotiation.approve_commercial",
    "negotiation.propose",
    "negotiation.run",
    "negotiation.view",
    "notifications.send",
    "payables.gst.view",
    "payables.view",
    "planner.notify",
    "planner.view",
    "procurement_assistant.use",
    "purchase_orders.close",
    "receiving.record",
    "receiving.view",
    "reporting.reports.view",
    "reporting.view",
    "service_orders.certify",
    "service_orders.create",
    "service_orders.view",
    "vendors.relationship.check",
    "vendors.view",
}


def test_company_designation_defaults_are_per_organisation(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    pm_a, _ = acx.member(a, "procurement_manager")
    pm_b, _ = acx.member(b, "procurement_manager")
    assert (
        put(
            acx,
            a.admin,
            "roles/procurement_manager/permissions",
            {"grant": ["organisations.configure"]},
        )
        == 204
    )
    assert set(acx.perms(a, pm_a)) == PROCUREMENT_MANAGER | {"organisations.configure"}
    assert set(acx.perms(b, pm_b)) == PROCUREMENT_MANAGER


def test_inheritance_only_when_configured(acx: Acx) -> None:
    b = acx.buyer()
    store, _ = acx.member(b, "store_manager")
    put(
        acx,
        b.admin,
        "roles/procurement_manager/permissions",
        {"grant": ["organisations.configure"]},
    )
    own = everyday(_SM) | {
        "inventory.assets.manage",
        "inventory.stock.move",
        "inventory.view",
        "invoices.view",
        "procurement_assistant.use",
        "receiving.record",
        "receiving.view",
    }
    assert set(acx.perms(b, store)) == own
    assert (
        put(acx, b.admin, "roles/store_manager/inherits", {"inherits": ["procurement_manager"]})
        == 204
    )
    assert set(acx.perms(b, store)) == own | PROCUREMENT_MANAGER | {"organisations.configure"}
    assert (
        put(acx, b.admin, "roles/procurement_manager/inherits", {"inherits": ["store_manager"]})
        == 409
    )
    assert put(acx, b.admin, "roles/ceo/inherits", {"inherits": ["super_admin"]}) == 403
    assert put(acx, b.admin, "roles/store_manager/inherits", {"inherits": []}) == 204
    assert set(acx.perms(b, store)) == own


# -- scopes -----------------------------------------------------------------------------------


def test_scopes_deny_by_default(acx: Acx) -> None:
    b = acx.buyer()
    acx.world.entitle(Org(b.org_id, OrgKind.BUYER), "refmod.basic")
    p, q = uuid.uuid4(), uuid.uuid4()
    user, h = acx.member(b)
    url = "/api/v1/refmod/projects/{}/summary"
    assert acx.client.get(url.format(p), headers=h).status_code == 404
    assert (
        put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "project", "id": str(p)}]})
        == 204
    )
    assert acx.client.get(url.format(p), headers=h).status_code == 200
    assert acx.client.get(url.format(q), headers=h).status_code == 404
    assert (
        put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "department", "id": None}]})
        == 204
    )
    assert acx.client.get(url.format(p), headers=h).status_code == 404  # department scope only
    assert (
        put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "project", "id": None}]})
        == 204
    )
    assert acx.client.get(url.format(q), headers=h).status_code == 200
    assert acx.client.get(url.format(q), headers=b.admin).status_code == 200  # Super Admin: all


# -- privilege escalation ---------------------------------------------------------------------


def test_nobody_changes_their_own_access(acx: Acx) -> None:
    b = acx.buyer()
    for path, body in (
        (f"users/{b.admin_id}/roles", {"roles": ["super_admin", "ceo"]}),
        (f"users/{b.admin_id}/overrides", {"grant": [], "deny": []}),
        (f"users/{b.admin_id}/scopes", {"scopes": []}),
        ("roles/super_admin/permissions", {"grant": [], "revoke": []}),
        ("roles/super_admin/inherits", {"inherits": []}),
    ):
        assert put(acx, b.admin, path, body) == 403, path


STORE_IN_CHARGE = [
    "costing.rules.view",
    "inventory.view",
    "procurement_assistant.use",
    "projects.view",
    "purchase_orders.view",
    "receiving.record",
    "receiving.view",
]


def test_cannot_grant_or_assign_beyond_own_permissions(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    put(acx, b.admin, f"users/{manager}/overrides", {"grant": ["access.manage"]})
    target, _ = acx.member(b)
    # A role brings its default rights, so the manager cannot hand out one they lack.
    assert put(acx, mh, f"users/{target}/roles", {"roles": ["store_in_charge"]}) == 403
    put(
        acx,
        b.admin,
        f"users/{manager}/overrides",
        {"grant": ["access.manage", *STORE_IN_CHARGE]},
    )
    assert put(acx, mh, f"users/{target}/overrides", {"grant": ["organisations.configure"]}) == 403
    assert put(acx, mh, f"users/{target}/roles", {"roles": ["super_admin"]}) == 403
    assert put(acx, mh, "roles/ceo/permissions", {"grant": ["organisations.configure"]}) == 403
    assert put(acx, mh, f"users/{target}/overrides", {"grant": ["access.manage"]}) == 204
    assert (
        put(acx, mh, f"users/{target}/roles", {"roles": ["store_in_charge"]}) == 204
    )  # Store In-charge sees Inventory, Receive Material and the Assistant, which the manager holds


def test_platform_only_and_unknown_permissions_refused(acx: Acx) -> None:
    b = acx.buyer()
    target, _ = acx.member(b)
    for perm in ("entitlements.manage", "organisations.manage", "access.assign_initial_admin"):
        assert put(acx, b.admin, f"users/{target}/overrides", {"grant": [perm]}) == 403
        assert put(acx, b.admin, "roles/ceo/permissions", {"grant": [perm]}) == 403
    assert put(acx, b.admin, f"users/{target}/overrides", {"grant": ["made.up"]}) == 409
    assert put(acx, b.admin, f"users/{target}/roles", {"roles": ["platform_administrator"]}) == 409
    assert put(acx, b.admin, f"users/{target}/roles", {"roles": ["vendor"]}) == 409


def test_platform_only_permissions_never_effective_in_a_tenant(acx: Acx) -> None:
    b = acx.buyer()
    user, h = acx.member(b)
    with owner_engine().begin() as conn:  # bypassing the API on purpose
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id,"
                " effect) VALUES (:o, :u, 'entitlements.manage', 'grant')"
            ),
            {"o": b.org_id, "u": user},
        )
    assert "entitlements.manage" not in acx.perms(b, user)
    org2 = acx.world.org()
    r = acx.client.post(
        f"/api/v1/platform/organisations/{org2.id}/entitlements/grant",
        json={"capabilities": ["refmod.basic"]},
        headers=h,
    )
    assert r.status_code == 404


def test_super_admin_role_keeps_protected_permissions(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    put(
        acx,
        b.admin,
        f"users/{manager}/overrides",
        {"grant": ["access.manage", "organisations.configure"]},
    )
    assert put(acx, mh, "roles/super_admin/permissions", {"revoke": ["access.manage"]}) == 409


def test_stale_principal_cannot_grant_after_losing_permission(acx: Acx) -> None:
    """A principal object that still claims a permission it has lost in the database
    cannot grant it: the change re-resolves the actor's permissions in its transaction."""
    from app.core.errors import Forbidden
    from app.core.principal import Principal
    from app.platform.access import service

    b = acx.buyer()
    manager, _ = acx.member(b)
    put(acx, b.admin, f"users/{manager}/overrides", {"grant": ["access.manage"]})
    target, _ = acx.member(b)
    stale = Principal(
        manager, b.org_id, OrgKind.BUYER, frozenset({"access.manage", "organisations.configure"})
    )
    with (
        pytest.raises(Forbidden),
        tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=manager) as db,
    ):
        service.set_overrides(
            db, stale, user_id=target, grant={"organisations.configure"}, deny=set()
        )


# -- audit ----------------------------------------------------------------------------------


def test_every_permission_change_is_audited_with_before_and_after(acx: Acx) -> None:
    b = acx.buyer()
    user, _ = acx.member(b)
    put(acx, b.admin, f"users/{user}/roles", {"roles": ["store_in_charge"]})
    put(
        acx,
        b.admin,
        f"users/{user}/overrides",
        {"grant": ["organisations.configure"], "deny": ["access.manage"]},
    )
    put(acx, b.admin, "roles/store_in_charge/permissions", {"grant": ["organisations.configure"]})
    put(acx, b.admin, "roles/store_manager/inherits", {"inherits": ["store_in_charge"]})
    put(acx, b.admin, f"users/{user}/scopes", {"scopes": [{"type": "site", "id": None}]})
    events = dict(acx.audit(b.org_id))
    assert events["access.roles_changed"]["after"] == ["store_in_charge"]
    assert events["access.overrides_changed"]["after"] == {
        "organisations.configure": "grant",
        "access.manage": "deny",
    }
    assert events["access.role_defaults_changed"]["after"] == sorted(
        ["organisations.configure", *STORE_IN_CHARGE]
    )
    assert events["access.inheritance_changed"]["after"] == ["store_in_charge"]
    assert events["access.scopes_changed"]["after"] == [["site", "None"]]
    with pytest.raises(DBAPIError):
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE audit_events SET data = '{}' WHERE org_id = :o"), {"o": b.org_id}
            )


def test_explanation_shows_sources(acx: Acx) -> None:
    b = acx.buyer()
    user, _ = acx.member(b, "store_in_charge")
    put(acx, b.admin, "roles/store_in_charge/permissions", {"grant": ["organisations.configure"]})
    put(acx, b.admin, f"users/{user}/overrides", {"deny": ["organisations.configure"]})
    e = acx.client.get(f"/api/v1/access/users/{user}/permissions", headers=b.admin).json()
    assert e["roles"] == ["store_in_charge"]
    assert e["from_roles"] == {
        "store_in_charge": sorted(["organisations.configure", *STORE_IN_CHARGE])
    }
    assert e["denied_overrides"] == ["organisations.configure"]
    assert e["effective"] == STORE_IN_CHARGE


def test_a_person_reads_their_own_access_and_only_their_own(acx: Acx) -> None:
    b = acx.buyer()
    user, h = acx.member(b, "store_in_charge")
    put(acx, b.admin, "designations", {"names": {"store_in_charge": "Godown keeper"}})
    me = acx.client.get("/api/v1/me/access", headers=h).json()
    assert (me["user_id"], me["org_id"], me["org_kind"]) == (str(user), str(b.org_id), "buyer")
    assert me["full_name"] == "User" and me["org_name"] == f"org-{b.org_id}"
    assert me["roles"] == [{"code": "store_in_charge", "name": "Godown keeper"}]
    assert me["permissions"] == acx.perms(b, user)
    admin = acx.client.get("/api/v1/me/access", headers=b.admin).json()
    assert "access.manage" in admin["permissions"] and "access.manage" not in me["permissions"]
    acx.client.cookies.clear()
    assert acx.client.get("/api/v1/me/access").status_code == 401
