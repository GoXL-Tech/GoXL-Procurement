"""Invented companies and people for the browser checks. Called by run.sh only.

Companies and users come from the back end's own test harness; every material goes in
through the real API.
"""

import json
import os
import sys

settings = {k: v for k, v in os.environ.items() if k.startswith("GOXL_")}
from tests.access_harness import PW, Acx  # noqa: E402  (loads tests.conftest, see below)
from tests.conftest import Org, TokenAuthenticator, World  # noqa: E402

os.environ.update(settings)  # conftest points at its own database; go back to ours
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.principal import OrgKind  # noqa: E402
from app.main import create_app  # noqa: E402

get_settings.cache_clear()
if "goxl_material_ui_test" not in get_settings().database_owner_url:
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

    def viewer(who):
        """Somebody given `materials.view` and nothing else, through the real endpoint."""
        uid, email = acx.user(who["org"])
        client.cookies.clear()
        r = client.put(
            f"/api/v1/access/users/{uid}/overrides",
            json={"grant": ["materials.view"], "revoke": []},
            headers=who["headers"],
        )
        assert r.status_code == 204, r.text
        return email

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

    out = {
        "pw": PW,
        "first": first,
        "second": second,
        "otherItem": other["id"],
        "noPermission": acx.user(first["org"])[1],
        "unlicensed": company(licensed=False)["admin"],
        "empty": company()["admin"],
        "changing": changing,
        "neighbour": neighbour,
        "viewer": viewer(changing),
    }
    for value in out.values():
        if isinstance(value, dict):
            del value["headers"]
    with open(sys.argv[1], "w") as f:
        json.dump(out, f)
