"""Invented companies and people for the browser checks. Called by run.sh only.

Companies and users come from the back end's own test harness; every material goes in
through the real API.
"""

import json
import os
import sys
import uuid

settings = {k: v for k, v in os.environ.items() if k.startswith("GOXL_")}
from tests.access_harness import PW, Acx  # noqa: E402  (loads tests.conftest, see below)
from tests.conftest import Org, TokenAuthenticator, World  # noqa: E402

os.environ.update(settings)  # conftest points at its own database; go back to ours
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import tenant_session  # noqa: E402
from app.core.principal import OrgKind  # noqa: E402
from app.main import create_app  # noqa: E402
from app.modules.materials import ledger, service  # noqa: E402

get_settings.cache_clear()
if "/goxl_material_ui_" not in get_settings().database_owner_url:
    raise SystemExit("refusing to fill a database other than the throwaway one")

KINDS = [
    ("STL", "MT", "Steel plate", "7208", "IS 2062 E250", ["SAIL", "Tata"]),
    ("CEM", "Bag", "OPC 53 cement", "2523", None, []),
    ("CBL", "m", "LT cable", "8544", None, []),
]

with TestClient(create_app()) as client:
    acx = Acx(client, World(client=client, auth=TokenAuthenticator()))

    def company(licensed=True):
        org, uid, email = acx.pending_buyer()
        assert acx.activate(org, uid) == 200
        if licensed:
            acx.world.entitle(Org(org, OrgKind.BUYER), "materials.catalogue")
        return {"org": str(org), "admin": email, "headers": acx.login(email)}

    def post(who, path, **body):
        client.cookies.clear()
        r = client.post("/api/v1/materials" + path, json=body, headers=who["headers"])
        assert r.status_code in (200, 201), r.text
        return r.json()

    def request(who, method, path, body):
        client.cookies.clear()
        r = client.request(method, "/api/v1" + path, json=body, headers=who["headers"])
        assert r.status_code in (200, 201, 204), r.text
        return r.json() if r.content else None

    def person(who, *permissions, team=()):
        """Somebody given exactly these permissions and put on these projects' teams,
        through the real endpoints."""
        uid, email = acx.user(who["org"])
        request(who, "PUT", f"/access/users/{uid}/overrides", {"grant": list(permissions)})
        for project in team:
            request(
                who,
                "POST",
                f"/projects/{project}/team",
                {"user_id": str(uid), "project_role": "project_manager"},
            )
        return email

    def project(who, code, name):
        body = {"code": code, "name": name, "business_model": "epc"}
        return request(who, "POST", "/projects", body)["id"]

    def reported(who, record, **what):
        """What the order and receipt modules would report. Each in its own transaction, so
        each has its own time."""
        org = uuid.UUID(who["org"])
        with tenant_session(org_id=org, org_kind=OrgKind.BUYER) as db:
            assert record(
                db,
                org_id=org,
                source_module="test_orders",
                source_event_id=uuid.uuid4().hex,
                **what,
            )

    def fill(who, count):
        cats = {
            code: post(who, "/categories", code=code, name=name)["id"]
            for code, name in [
                ("STL", "Structural Steel"),
                ("CEM", "Cement"),
                ("CBL", "Cables & Conductors"),
                ("PMP", "Pumps"),
            ]
        }
        for i in range(1, count + 1):
            code, uom, name, hsn, spec, brands = KINDS[i % 3]
            item = post(
                who,
                "/items",
                item_code=f"{code}-{i:03d}",
                description=f"{name} grade {i}",
                uom=uom,
                category_id=cats[code],
                specification=spec,
                hsn_code=hsn,
                approved_brands=brands,
            )
            if i % 10 == 0:
                post(who, f"/items/{item['id']}/deactivate")

    first = company()  # phase 1: read only, so the counts stay fixed
    fill(first, 60)
    post(
        first,
        "/items",
        item_code="XSS-001",
        uom="Nos",
        description="<img src=x onerror=window.__xss=1><b>bold</b>",
        specification="<script>window.__xss=1</script>",
        approved_brands=["<i>brand</i>"],
    )
    second = company()
    other = post(second, "/items", item_code="OTHER-001", description="Second company", uom="Nos")

    changing = company()  # phase 2 writes here
    fill(changing, 40)
    neighbour = company()
    post(neighbour, "/items", item_code="NEXT-001", description="Neighbour", uom="Nos")

    # phase 3: projects, rates, quantities and prices
    rates = company()
    acx.world.entitle(Org(uuid.UUID(rates["org"]), OrgKind.BUYER), "materials.price_history")
    fill(rates, 30)
    client.cookies.clear()
    listed = client.get("/api/v1/materials/items?limit=200", headers=rates["headers"]).json()
    ids = {i["item_code"]: i["id"] for i in listed["items"]}
    dahej = project(rates, "EPC-001", "Dahej Utilities")
    halol = project(rates, "MFG-002", "Halol Press Line")
    bare = project(rates, "NEW-003", "<b>Not started</b>")

    def line(where, code, **values):
        request(rates, "PUT", f"/materials/projects/{where}/items/{ids[code]}", values)

    line(
        dahej,
        "STL-003",
        tender_rate_paise=7200050,
        capex_rate_paise=7050000,
        approved_qty="420.125",
        source="boq",
        source_ref="BOQ-17",
    )
    line(dahej, "CEM-001", tender_rate_paise=0, approved_qty="0")
    line(dahej, "CBL-002", benchmark_rate_paise=98000)
    line(halol, "STL-003", tender_rate_paise=6900000, approved_qty="12")

    org = uuid.UUID(rates["org"])
    with tenant_session(org_id=org, org_kind=OrgKind.BUYER) as db:
        steel = service.project_line_id(db, uuid.UUID(dahej), uuid.UUID(ids["STL-003"]))
        cement = service.project_line_id(db, uuid.UUID(dahej), uuid.UUID(ids["CEM-001"]))
    for kind, qty in [
        ("ordered", "300"),
        ("ordered", "50.5"),
        ("cancelled", "20"),
        ("received", "110.2505"),
    ]:
        reported(rates, ledger.record_quantity, project_line_id=steel, kind=kind, qty=qty)
    reported(rates, ledger.record_quantity, project_line_id=cement, kind="received", qty="7")
    for rate, where, ref in [
        (7100000, dahej, "PO-1"),
        (6800075, halol, "PO-2"),
        (7350000, None, None),
    ]:
        reported(
            rates,
            ledger.record_price,
            item_id=uuid.UUID(ids["STL-003"]),
            unit_rate_paise=rate,
            project_id=uuid.UUID(where) if where else None,
            po_ref=ref,
        )
    for n in range(55):
        reported(
            rates, ledger.record_price, item_id=uuid.UUID(ids["CEM-001"]), unit_rate_paise=39500 + n
        )

    see = ("materials.view", "projects.view")
    unpriced = company()  # has the catalogue but not the price history licence
    post(unpriced, "/items", item_code="PLAIN-1", description="No price licence", uom="Nos")

    # phase 4: bulk uploads. Nothing else may write to these companies.
    bulk = company()
    fill(bulk, 6)
    client.cookies.clear()
    listed = client.get("/api/v1/materials/items?limit=200", headers=bulk["headers"]).json()
    bulk_ids = {i["item_code"]: i["id"] for i in listed["items"]}
    plant = project(bulk, "UPL-001", "Plant One")
    closed = project(bulk, "UPL-002", "Plant Two")
    request(
        bulk,
        "PUT",
        f"/materials/projects/{plant}/items/{bulk_ids['STL-003']}",
        {"tender_rate_paise": 7200050, "capex_rate_paise": 7050000, "approved_qty": "420.125"},
    )
    outsider = company()
    post(outsider, "/categories", code="OUT", name="Only next door")

    # phase 5: the final checks, again with companies of their own
    final = company()
    fill(final, 60)
    client.cookies.clear()
    listed = client.get("/api/v1/materials/items?limit=200", headers=final["headers"]).json()
    final_ids = {i["item_code"]: i["id"] for i in listed["items"]}
    site = project(final, "FIN-001", "Final One")
    away = project(final, "FIN-002", "Final Two")
    every = {
        "tender_rate_paise": 7200050,
        "capex_rate_paise": 7050000,
        "benchmark_rate_paise": 6900000,
        "approved_qty": "420.125",
    }
    for code in ("STL-003", "CEM-001", "CBL-002"):
        request(final, "PUT", f"/materials/projects/{site}/items/{final_ids[code]}", every)

    out = {
        "final": final,
        "finalIds": final_ids,
        "site": site,
        "away": away,
        "finalViewer": person(final, *see, team=[site]),
        "finalEngineer": person(final, *see, "materials.manage", team=[site]),
        "bulk": bulk,
        "bulkIds": bulk_ids,
        "plant": plant,
        "closed": closed,
        "outsider": outsider,
        "bulkViewer": person(bulk, *see, team=[plant]),
        "bulkEngineer": person(bulk, *see, "materials.manage", team=[plant]),
        "bulkOverseer": person(bulk, "materials.view", "materials.manage", "projects.view_all"),
        "rates": rates,
        "ids": ids,
        "dahej": dahej,
        "halol": halol,
        "bare": bare,
        "engineer": person(rates, *see, "materials.manage", team=[dahej]),
        "looker": person(rates, *see, team=[dahej, halol]),
        "noTeam": person(rates, *see),
        "noProjectPermission": person(rates, "materials.view", "materials.manage"),
        "seesAllButNoScope": person(rates, "materials.view", "projects.view_all"),
        "unpriced": unpriced,
        "pw": PW,
        "first": first,
        "second": second,
        "otherItem": other["id"],
        "noPermission": acx.user(first["org"])[1],
        "unlicensed": company(licensed=False)["admin"],
        "empty": company()["admin"],
        "changing": changing,
        "neighbour": neighbour,
        "viewer": person(changing, "materials.view"),
    }
    for value in out.values():
        if isinstance(value, dict) and "headers" in value:
            del value["headers"]
    with open(sys.argv[1], "w") as f:
        json.dump(out, f)
