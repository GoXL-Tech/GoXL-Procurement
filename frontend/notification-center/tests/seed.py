"""Two invented companies, each with alerts and with stock that needs a reminder. Called by
the test kit only. Everything but the alerts goes in through the real API."""

import json
import os
import sys

settings = {k: v for k, v in os.environ.items() if k.startswith("GOXL_")}
from tests.access_harness import PW, Acx  # noqa: E402  (loads tests.conftest, see below)
from tests.conftest import Org, TokenAuthenticator, World  # noqa: E402

os.environ.update(settings)  # conftest points at its own database; go back to ours
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import tenant_session  # noqa: E402
from app.core.principal import OrgKind  # noqa: E402
from app.main import create_app  # noqa: E402
from app.platform.notifications.public import notify_many  # noqa: E402

get_settings.cache_clear()
if "/goxl_material_ui_" not in get_settings().database_owner_url:
    raise SystemExit("refusing to fill a database other than the throwaway one")

with TestClient(create_app()) as client:
    acx = Acx(client, World(client=client, auth=TokenAuthenticator()))

    def company(name):
        org, uid, email = acx.pending_buyer()
        assert acx.activate(org, uid) == 200
        for capability in ("materials.catalogue", "inventory.core"):
            acx.world.entitle(Org(org, OrgKind.BUYER), capability)
        headers = acx.login(email)

        def post(path, **body):
            client.cookies.clear()
            r = client.post("/api/v1" + path, json=body, headers=headers)
            assert r.status_code in (200, 201), r.text
            return r.json()

        project = post("/projects", code=f"{name}-P1", name=name, business_model="epc")["id"]
        store = post(
            "/inventory/stores",
            project_id=project,
            name=f"{name} store",
            kind="Site store",
        )["id"]
        for n in (1, 2):
            post(
                "/inventory/stock",
                store_id=store,
                item_code=f"{name}-{n}",
                description=f"{name} cement",
                uom="Bag",
                rate_paise=100,
                min_qty="10",
                opening_qty="1",
            )
        with tenant_session(org_id=org, org_kind=OrgKind.BUYER, user_id=uid) as db:
            for n in range(22):
                notify_many(
                    db,
                    org_id=org,
                    recipient_user_ids=[uid],
                    source_module="materials",
                    event_type="test",
                    title=f"{name} alert {n}",
                )
        officer, colleague = acx.user(org)  # the person the stock reminders go to
        acx.grant_role(org, officer, "procurement_officer")
        return {"org": str(org), "email": email, "colleague": colleague}

    out = {"red": company("RED"), "blue": company("BLUE"), "pw": PW}

with open(sys.argv[1], "w") as f:
    json.dump(out, f)
