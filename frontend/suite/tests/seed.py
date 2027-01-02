"""An invented company that has made one whole purchase, for the browser checks.

The purchase is the back end's own `tests/test_full_procurement.py`, run against the
throwaway database; the rest goes in through the real API. Called by run.sh only.
"""

import datetime as dt
import json
import os
import sys

settings = {k: v for k, v in os.environ.items() if k.startswith("GOXL_")}
from sqlalchemy import text  # noqa: E402

from tests import test_full_procurement as journey  # noqa: E402
from tests.access_harness import PW, Acx  # noqa: E402
from tests.conftest import TokenAuthenticator, World  # noqa: E402
from tests.test_super_admin_policy import officer  # noqa: E402

os.environ.update(settings)  # conftest points at its own database; go back to ours
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import owner_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.platform.relay.public import drain  # noqa: E402

get_settings.cache_clear()
if "/goxl_material_ui_" not in get_settings().database_owner_url:
    raise SystemExit("refusing to fill a database other than the throwaway one")

TODAY = dt.date.today()
day = lambda n: (TODAY + dt.timedelta(days=n)).isoformat()  # noqa: E731
kept = {}


class Keeping(journey.Negotiating):
    """The journey's own set-up, remembered so that this file can go on from it."""

    def __init__(self, acx):
        super().__init__(acx)
        kept["n"] = self


journey.Negotiating = Keeping
emails = {}


class Known(Acx):
    def login(self, email):
        headers = super().login(email)
        emails[headers["Authorization"]] = email
        return headers


with TestClient(create_app()) as client:
    acx = Known(client, World(client=client, auth=TokenAuthenticator()))
    journey.test_one_purchase_from_need_to_payment(acx)
    n = kept["n"]
    ready, admin, org = n.q.ready, n.admin, n.b.org_id

    def call(method, path, headers=admin, **kw):
        client.cookies.clear()
        r = client.request(method, f"/api/v1/{path}", headers=headers, **kw)
        assert r.status_code < 300, f"{method} {path}: {r.status_code} {r.text}"
        return r.json() if r.content else None

    # A company of its own, so that changing its rules disturbs no other suite.
    rules_company = acx.buyer()

    # -- names a person can read
    people = {"admin": admin, "pm": n.pm, "officer": n.po, "engineering": n.eh}
    people |= {"approver": ready.approver, "raiser": ready.raiser}
    people |= {"vendorA": n.a.h, "vendorB": n.v_b.h}
    names = {
        "admin": "Anita Rao",
        "pm": "Prakash Menon",
        "officer": "Omkar Shah",
        "engineering": "Esha Kulkarni",
        "approver": "Meera Joshi",
        "raiser": "Ravi Patel",
        "vendorA": "Asha Traders",
        "vendorB": "Bharat Cement",
    }
    with owner_engine().begin() as db:

        def rename(what, table, column, value, key, where):
            db.execute(
                text(f"UPDATE {table} SET {column} = :v WHERE {key} = :k"), {"v": value, "k": where}
            )

        for who, name in names.items():
            rename(who, "users", "full_name", name, "email", emails[people[who]["Authorization"]])
        rename("company", "organisations", "name", "Narmada Infra Projects", "id", org)
        rename("a", "organisations", "name", "Asha Steel & Cement", "id", n.a.org_id)
        rename("b", "organisations", "name", "Bharat Cement Agency", "id", n.v_b.org_id)
        # The guard that keeps a vendor's legal name is right in the product; here the invented
        # companies are only given different names.
        db.execute(text("ALTER TABLE vendor_profiles DISABLE TRIGGER USER"))
        for vendor, name in ((n.a, "Asha Steel & Cement"), (n.v_b, "Bharat Cement Agency")):
            rename("shown", "vendor_profiles", "display_name", name, "org_id", vendor.org_id)
        db.execute(text("ALTER TABLE vendor_profiles ENABLE TRIGGER USER"))
        rename(
            "buyer",
            "buyer_vendor_relationships",
            "buyer_name",
            "Narmada Infra Projects",
            "org_id",
            org,
        )
        for (other,) in db.execute(
            text("SELECT id FROM organisations WHERE name LIKE 'org-%'")
        ).all():
            rename("rest", "organisations", "name", "Test company", "id", other)

    # -- services, a service order, a bulk order, an asset, a CAPEX draft
    category = call("POST", "services/categories", json={"code": "CIV", "name": "Civil works"})
    service = call(
        "POST",
        "services/items",
        json={
            "service_code": "SRV-SHUT",
            "title": "Shuttering work",
            "unit": "sqm",
            "sac_code": "995421",
            "category_id": category["id"],
        },
    )
    call(
        "PUT",
        f"services/projects/{ready.project_id}/items/{service['id']}",
        json={"tender_rate_paise": 50000, "capex_rate_paise": 47000, "approved_qty": "900"},
    )
    call(
        "PUT",
        "service-orders/standards",
        json={"tds_section": "194C_company", "retention_bp": 500},
    )
    order = call(
        "POST",
        "service-orders",
        json={
            "vendor_org_id": str(n.a.org_id),
            "title": "Shuttering, Block A",
            "site": "Block A",
            "project_id": ready.project_id,
            "lines": [{"item_id": service["id"], "qty": "100", "rate_paise": 45000}],
        },
    )
    store = call("GET", "inventory/stores")[0]["id"]
    bulk = call(
        "POST",
        "bulk-orders",
        json={
            "item_id": ready.item_id,
            "vendor_org_id": str(n.a.org_id),
            "reference_project_id": ready.project_id,
            "quantity": "2000",
            "rate_paise": 38000,
            "gst_bp": 2800,
            "valid_till": day(120),
            "allocations": [
                {"project_id": ready.project_id, "store_id": store, "quantity": "1500"}
            ],
        },
    )
    call(
        "POST",
        "inventory/assets",
        json={
            "name": "Concrete mixer",
            "asset_class": next(iter(call("GET", "inventory/asset-policies")["classes"])),
            "project_id": ready.project_id,
            "purchase_date": day(-200),
            "cost_paise": 45000000,
        },
    )
    draft = call(
        "POST",
        "capex/drafts",
        json={
            "business_model": "epc",
            "code": "EPC-DRAFT",
            "name": "Vapi Effluent Plant",
            "contract_value_paise": 5000000000,
            "duration_months": 18,
            "start_date": day(20),
            "state": "Gujarat",
            "target_saving_bp": 700,
        },
    )
    call(
        "POST",
        f"capex/drafts/{draft['id']}/lines",
        json={
            "description": "TMT bar Fe500D",
            "uom": "MT",
            "tender_rate_paise": 6200000,
            "quantity": "120",
            "line_type": "material",
        },
    )
    call(
        "POST",
        f"capex/projects/{ready.project_id}/tender/conditions",
        json={
            "kind": "Penalty",
            "quoted_text": "Liquidated damages of 0.5% a week, capped at 5%.",
            "risk": "high",
        },
    )

    # -- a project from its BOQ, a rule in discussion and a change that waits
    boq = (
        "Item,Description,Unit,Qty,Rate,Amount\n"
        "1,Providing and laying RCC M25 grade concrete in footings,Cum,100,8000,800000\n"
        "2,Providing and fixing TMT reinforcement Fe500D,MT,10,90000,900000\n"
        "3,Earth work excavation in ordinary soil,Cum,500,300,150000\n"
    )
    read = call("POST", "costing/drafts/text", json={"text": boq.replace(",", "  ")})
    read = call("POST", "costing/drafts", files={"file": ("Shed BOQ.csv", boq.encode())})
    made = call(
        "POST",
        f"costing/drafts/{read['id']}/project",
        json={
            "code": "BOQ-01",
            "name": "Storage Shed, Dahej",
            "business_model": "civil_infrastructure",
            "duration_months": 6,
            "start_date": day(5),
        },
    )
    call("POST", "costing/rules", json={"kind": "waste", "words": "concrete", "amount": "3"})
    call(
        "POST",
        f"costing/projects/{made['project_id']}/extras",
        json={"description": "Extra plinth protection", "unit": "sqm", "quantity": "40"},
    )
    # -- its schedule, some work done and the first bill to the client
    at = f"projects/{made['project_id']}"
    plan = call("POST", f"schedule/{at}/draft", json={"start_date": day(5), "months": 6})
    call("PATCH", f"schedule/{at}/activities/{plan['activities'][1]['id']}", json={"percent": 30})
    words = b"The contractor shall complete the foundation within 45 days of the start. " * 2
    call("POST", f"schedule/{at}/documents", files={"file": ("Contract R0.txt", words)})
    first = call("GET", f"client-billing/{at}")["lines"][0]
    work = {"lines": [{"line_id": first["id"], "done": "40"}]}
    call("PUT", f"client-billing/{at}/work", json=work)
    call("POST", f"client-billing/{at}/bills", json={"bill_date": day(0)})
    drain()

    out = {
        "pw": PW,
        "rulesAdmin": emails[rules_company.admin["Authorization"]],
        "boqProject": made["project_id"],
        "org": str(org),
        "project": ready.project_id,
        "item": ready.item_id,
        "service": service["id"],
        "serviceOrder": order["id"],
        "bulk": bulk["id"],
        "draft": draft["id"],
        "vendorAOrg": str(n.a.org_id),
        "vendorBOrg": str(n.v_b.org_id),
        "platform": emails[acx.platform_admin()["Authorization"]],
        **{who: emails[h["Authorization"]] for who, h in people.items()},
    }
    for role in ("accounts_finance", "store_manager", "ceo"):
        uid, h = acx.member(n.b, role)
        out[role] = emails[h["Authorization"]]
        body = {"user_id": str(uid), "project_role": "project_manager"}
        if role == "store_manager":
            call("POST", f"projects/{ready.project_id}/team", json=body)
    # A company member who will take over as Super Admin, and the two officers it needs.
    # In a company of its own, so that it disturbs no other suite.
    lost = acx.buyer()
    uid, h = acx.member(lost, "store_manager")
    out |= {"lostOrg": str(lost.org_id), "lostAdmin": emails[lost.admin["Authorization"]]}
    out["nominee"] = emails[h["Authorization"]]
    for who in ("officer1", "officer2"):
        out[who] = emails[officer(acx)["Authorization"]]
    # And one whose look is changed.
    own = acx.buyer()
    out["brandAdmin"] = emails[own.admin["Authorization"]]
    out["brandStore"] = emails[acx.member(own, "store_manager")[1]["Authorization"]]
    with owner_engine().begin() as db:
        for who, name in (("nominee", "Nisha Verma"), ("officer1", "Gita Nair")):
            db.execute(
                text("UPDATE users SET full_name = :n WHERE email = :e"), {"n": name, "e": out[who]}
            )
        rename("lost", "organisations", "name", "Sahyadri Constructions", "id", lost.org_id)
        rename("brand", "organisations", "name", "Example Builders", "id", own.org_id)
    with open(sys.argv[1], "w") as f:
        json.dump(out, f)
