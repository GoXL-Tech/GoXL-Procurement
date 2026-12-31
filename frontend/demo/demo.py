"""The demo page: the prototype with Analytics & Reports, Past Data & Forecast and Market
Rate Intelligence on the real back end (screens.js). Run from `backend/`:

    uv run python ../frontend/demo/demo.py record /some/folder/goxl-demo.html
    uv run python ../frontend/demo/demo.py live

Both fill a throwaway database (GOXL_TEST_DB, wiped first) with a sample company through the
API itself and load the government's price files from the internet. `record` then asks the
back end for every filter the pages offer and writes one HTML file that opens anywhere.
`live` serves the page on this computer with every question answered by the back end.

For demonstrations only: `live` signs every visitor in as the sample company's Super Admin,
so it listens on the loopback address and must never be exposed.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))

from sqlalchemy import text  # noqa: E402
from tests import conftest  # noqa: E402  (first: it points the app at the test database)

from app.core.db import owner_engine, tenant_session  # noqa: E402
from app.core.principal import OrgKind  # noqa: E402
from app.integrations.messaging import Messaging, SimulatedMessenger  # noqa: E402
from app.modules.market_rates.fetch import fetch_and_load  # noqa: E402
from app.platform.relay.public import drain  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from tests.access_harness import Acx  # noqa: E402
from tests.test_service_orders import licence  # noqa: E402
from tests.vendor_helpers import act, buyer, check, invite, register  # noqa: E402

API = "/api/v1"
PORT = 5180
PAST = HERE.parents[1] / "backend" / "app" / "demo" / "past-purchases.csv"
PROTOTYPE = HERE.parent / "prototype" / "meridian-procurement-suite.html"
BOOT = "/* ==== boot ==== */"
CHART_JS = "https://registry.npmjs.org/chart.js/-/chart.js-4.4.1.tgz"
LICENCES = (
    "materials.catalogue", "requisitions.core", "rfq.core", "quotations.core",
    "purchase_orders.core", "receiving.core", "inventory.core", "reporting.insights",
    "market_rates.intelligence",
)  # fmt: skip
PROJECTS = (
    ("EPC-001", "Dahej Petrochemical Utilities Complex", "epc"),
    ("MFG-002", "Halol Press Line Expansion", "manufacturing_capex"),
)
# The prototype's own materials: code, description, unit, category, project, tender rate,
# CAPEX rate, approved quantity, market benchmark, official index it follows
ITEMS = {
    i[0]: i
    for i in (
        ("STL-001", "Structural steel sections – ISMB / ISMC / angles", "MT", "Structural Steel", "EPC-001", 72000, 70500, 600, 69090, "1314040004"),
        ("STL-002", "TMT reinforcement bars Fe500D", "MT", "Reinforcement Steel", "EPC-001", 61500, 60000, 900, 58800, "1314040000"),
        ("CEM-001", "OPC 53 grade cement (50 kg bag)", "Bag", "Cement", "EPC-001", 395, 385, 40000, 377.3, "1313050003"),
        ("CAB-001", "LT power cable XLPE, Aluminium, 3.5C × 240 sq.mm, armoured", "m", "Cables & Conductors", "EPC-001", 1210, 1180, 12000, 1156.4, "1317040001"),
        ("PIP-001", 'CS seamless pipe API 5L Gr.B, 8" NB Sch 40', "m", "Piping & Fittings", "EPC-001", 4150, 4050, 2500, 4060, None),
        ("VLV-001", 'Gate valve 6", Class 150, WCB body, flanged RF', "Nos", "Valves", "EPC-001", 38500, 37000, 120, 36600, None),
        ("CU-002", "Copper earthing strip 25 × 3 mm", "kg", "Aluminium & Copper", "EPC-001", 820, 800, 6000, 784, "1314090001"),
        ("HSD-001", "High-speed diesel for DG sets & equipment", "L", "Fuel & Lubricants", "EPC-001", 92, 90, 120000, 88.2, "1202000005"),
        ("MSP-001", "MS plate 40 mm for press frame", "MT", "Structural Steel", "MFG-002", 74500, 73000, 180, 71540, None),
        ("BRG-001", "Spherical roller bearing 22318 E", "Nos", "Bearings & Power Transmission", "MFG-002", 21800, 21000, 60, 20900, None),
    )
}  # fmt: skip
LINKED_FROM = "2025-04-01"
# code, quantity, lowest rate, received, rejected, days from requisition to order
ORDERS = (
    ("CEM-001", 4000, 378, 4000, 40, 9), ("CEM-001", 8000, 368, 5000, 0, 12),
    ("STL-002", 120, 60200, 70, 2, 14), ("HSD-001", 20000, 88.5, 20000, 0, 6),
    ("MSP-001", 60, 72900, 0, 0, 18), ("BRG-001", 24, 20350, 24, 0, 11),
    ("CU-002", 1500, 795, 0, 0, 13),
)  # fmt: skip
OPEN_RFQS = (("STL-001", 150, 74600), ("CAB-001", 3000, 1490), ("PIP-001", 600, 4010))


def ok(r: Any) -> Any:
    if r.status_code not in (200, 201, 204):
        raise SystemExit(f"{r.request.method} {r.request.url}: {r.status_code} {r.text[:600]}")
    if not r.content:
        return None
    return r.json() if "json" in r.headers["content-type"] else r.text


def fill(app: Any, cl: TestClient) -> dict[str, str]:
    """The sample company. Returns its Super Admin's request headers."""
    conftest.sync_registry(app.state.registry)
    acx = Acx(cl, conftest.World(cl, conftest.TokenAuthenticator()))
    b = buyer(acx)
    h = b.admin
    licence(b, *LICENCES)

    def send(method: str, path: str, by: dict[str, str] = h, **kw: Any) -> Any:
        return ok(cl.request(method, f"{API}/{path}", headers=by, **kw))

    raiser_id, raiser = acx.member(b, "engineer_in_charge")
    approver_id, approver = acx.member(b, "project_manager")
    keeper_id, keeper = acx.member(b, "store_manager")
    incharge_id, _ = acx.member(b, "store_in_charge")
    grants = ["requisitions.raise", "requisitions.view", "materials.view"]
    send("PUT", f"access/users/{raiser_id}/overrides", json={"grant": grants})
    projects, stores = {}, {}
    for code, name, model in PROJECTS:
        new = {"code": code, "name": name, "business_model": model, "state": "Gujarat"}
        p = projects[code] = send("POST", "projects", json=new)["id"]
        send("PUT", f"projects/{p}/departments",
             json={"departments": [{"name": "Civil", "capex_share_bp": 10000}]})  # fmt: skip
        send("POST", f"projects/{p}/status", json={"status": "active"})
        for user, role in ((raiser_id, "engineer_in_charge"), (approver_id, "project_manager")):
            send("POST", f"projects/{p}/team", json={"user_id": str(user), "project_role": role})
        stores[code] = send("POST", "inventory/stores", json={
            "project_id": p, "name": f"{code} main store", "kind": "Site store",
            "manager_user_id": str(keeper_id), "in_charge_user_id": str(incharge_id)})["id"]  # fmt: skip
    for kind in ("requisition", "order"):
        bands = [{"up_to_paise": None, "steps": ["project_manager"]}]
        send("PUT", f"approvals/rules/{kind}", json={"bands": bands})

    past = PAST.read_bytes()
    send("POST", "reporting/history/import", files={"file": ("past-purchases.csv", past, "text/csv")},
         data={"confirm": "true"})  # fmt: skip
    platform = acx.world.org(OrgKind.PLATFORM).id
    with tenant_session(org_id=platform, org_kind=OrgKind.PLATFORM) as db:
        loaded = fetch_and_load(db, org_id=platform)
    if loaded.get("history", {}).get("status") != "loaded":
        raise SystemExit(f"the government's older price list did not load: {loaded}")
    print("Government prices up to", loaded["last_month"])

    items = {}
    for code, what, unit, _, project, tender, capex, approved, market, index in ITEMS.values():
        new = {"item_code": code, "description": what, "uom": unit}
        i = items[code] = send("POST", "materials/items", json=new)["id"]
        send("PUT", f"materials/projects/{projects[project]}/items/{i}", json={
            "tender_rate_paise": round(tender * 100), "capex_rate_paise": round(capex * 100),
            "benchmark_rate_paise": round(market * 100), "approved_qty": str(approved)})  # fmt: skip
        if index:
            send("PUT", f"market-rates/links/{i}",
                 json={"commodity_code": index, "base_month": LINKED_FROM})  # fmt: skip

    sellers: dict[str, list[str]] = {}
    for row in csv.DictReader(past.decode().splitlines()):
        names = sellers.setdefault(row["Category"], [])
        if row["Vendor"] not in names:
            names.append(row["Vendor"])
    known: dict[str, Any] = {}

    def vendor(name: str) -> Any:
        if name not in known:
            v = known[name] = register(acx, legal_name=name)
            rel = invite(acx, b, v)["id"]
            act(acx, v.h, f"vendors/me/relationships/{rel}/accept")
            check(acx, h, b, v, rel)
            assert act(acx, h, f"vendors/relationships/{rel}/approve")[0] == 200
        return known[name]

    day = dt.date.today()

    def requisition(code: str, qty: float, approve: bool = True) -> str:
        r = send("POST", "requisitions", raiser, json={
            "project_id": projects[ITEMS[code][4]], "kind": "material", "item_id": items[code],
            "quantity": str(qty), "required_by": str(day + dt.timedelta(days=30)),
            "stock_justification": "Needed on site"})["id"]  # fmt: skip
        send("POST", f"requisitions/{r}/submit", raiser)
        if approve:
            asked = send("GET", f"requisitions/{r}")["approval_request_id"]
            send("POST", f"approvals/{asked}/approve", approver, json={})
            drain()
        return str(r)

    def rfq(code: str, qty: float, lowest: float | None) -> tuple[str, str]:
        r = requisition(code, qty)
        asked = [vendor(n) for n in sellers[ITEMS[code][3]][:3]]
        f = send("POST", "rfq", json={
            "requisition_id": r, "vendor_org_ids": [str(v.org_id) for v in asked],
            "quotation_deadline": str(day + dt.timedelta(days=10))})["id"]  # fmt: skip
        send("POST", f"rfq/{f}/release", json={})
        for n, v in enumerate(asked if lowest else ()):
            send("POST", f"quotations/rfqs/{f}/quote", v.h, json={
                "basic_rate_paise": round(lowest * (1 + 0.03 * n) * 100), "gst_bp": 1800,
                "delivery_days": 14 + 7 * n, "validity_days": 30, "credit_days": 45 - 15 * n,
                "technical_compliance": "compliant"})  # fmt: skip
        return r, f

    for code, qty, rate, received, rejected, days in ORDERS:
        r, f = rfq(code, qty, rate)
        quotes = send("GET", f"quotations/rfqs/{f}/comparison")["quotes"]
        best = next(q["id"] for q in quotes if q["rank"] == 1)
        award = send("POST", f"quotations/rfqs/{f}/award", json={"quotation_id": best})
        send("POST", f"approvals/{award['approval_id']}/approve", approver, json={})
        drain()
        po = next(p for p in send("GET", "purchase-orders") if p["award_id"] == award["id"])
        with owner_engine().begin() as conn:  # the sample requisition was raised days ago
            conn.execute(
                text("UPDATE requisitions SET created_at = created_at - make_interval(days => :d)"
                     " WHERE id = :r"), {"d": days, "r": r})  # fmt: skip
        if received:
            challan = send("POST", f"receiving/orders/{po['id']}/challans", keeper, data={
                "challan_no": f"CH-{po['number'][-4:]}", "challan_date": str(day),
                "qty": str(received), "store_id": stores[ITEMS[code][4]],
                "vehicle_no": "GJ06AB1234"},
                files={"file": ("challan.pdf", b"%PDF-1.4 sample", "application/pdf")})  # fmt: skip
            found: dict[str, str] = {"qty_received": str(received), "qty_rejected": str(rejected)}
            if rejected:
                found |= {"quality": "passed_with_remarks", "remarks": "Damaged in transit"}
            send("POST", f"receiving/challans/{challan['id']}/grn", keeper, json=found)
    for code, qty, rate in OPEN_RFQS:
        rfq(code, qty, rate)
    rfq("VLV-001", 40, None)
    requisition("CEM-001", 2000)
    requisition("STL-002", 80, approve=False)
    return h


def answers(cl: TestClient, h: dict[str, str]) -> dict[str, Any]:
    """Every question the three pages can ask, keyed as `keyOf` in screens.js does."""
    out: dict[str, Any] = {}

    def ask(path: str, stored_as: dict[str, Any] | None = None, **q: Any) -> Any:
        q = {k: v for k, v in q.items() if v not in (None, "")}
        name = q if stored_as is None else stored_as
        tail = "&".join(f"{k}={urllib.parse.quote(str(v), safe='')}" for k, v in sorted(name.items()))
        r = out[path + ("?" + tail if tail else "")] = ok(
            cl.get(f"{API}/{path}", params=q, headers=h)
        )
        return r

    projects = ask("projects")
    reports = ask("reporting/reports")
    for p in ("", *(p["id"] for p in projects)):
        ask("reporting/analytics", project_id=p)
        for r in reports:
            if ask(f"reporting/reports/{r['id']}", project_id=p)["available"]:
                ask(f"reporting/reports/{r['id']}/export.csv", project_id=p)
    past = ask("reporting/history/analysis")
    for year in ("", *past["years"]):
        for category in ("", *past["categories"]):
            for code in ("", *(p["code"] for p in projects)):
                ask("reporting/history/analysis", year=year, category=category, project=code)
    for c in ask("reporting/forecast")["by_category"]:
        ask("reporting/forecast", category=c["category"])
    for path in ("imports", "lines", "template"):
        ask(f"reporting/history/{path}")
    for m in ask("market-rates")["materials"]:
        path = f"market-rates/materials/{m['code']}/forecast"
        ask(path, {"by": "month"}, by="month", months=12, history=60)
        ask(path, by="year")
    for line in ask("market-rates/benchmarks")["rows"]:
        ask(f"market-rates/benchmarks/{line['project_line_id']}")
    return out


# Faults of the supplied prototype's other pages, mended in this copy only: three texts print
# "undefined"; "Login as" offers people whose only project is not in the sample data; one
# sample requisition has every approval but still waits for one, which stops the whole
# Material Requisitions page.
MENDED = (
    ("'System invoice · '+x.po)", "'System invoice'+(x.po?' · '+x.po:''))"),
    (
        """{h:'Other rights',f:r=>'<span class="sm">'+r[2]+'</span>'}""",
        """{h:'Other rights',f:r=>'<span class="sm">'+(r[2]||'–')+'</span>'}""",
    ),
    ("svc_cert:'Certify", "svc_approve:'Approve service / work orders',svc_cert:'Certify"),
    (
        "ac = ac0.filter(a => DB.inDemo(a, dm)",
        "ac = ac0.filter(a => (!a.projects || DB.data.projects.some(p =>"
        " a.projects.indexOf(p.code) >= 0)) && DB.inDemo(a, dm)",
    ),
    ("this.data = seed(); this.save(); }", "this.data = seed(); mendSample(); this.save(); }"),
)
APPROVED = (
    "window.mendSample=()=>DB.data.reqs.forEach(r=>{if(r.status==='Awaiting Approval'"
    "&&r.rq&&!r.rq.done&&!Flow.cur(r)){r.rq.done=true;r.status='Submitted'}});mendSample();"
)


def chart_js() -> str:
    import io
    import tarfile

    with urllib.request.urlopen(CHART_JS, timeout=60) as r:
        with tarfile.open(fileobj=io.BytesIO(r.read())) as t:
            f = t.extractfile("package/dist/chart.umd.js")
            assert f is not None
            return f.read().decode()


def page(given: str) -> str:
    """The prototype, unchanged on disk, with the three pages replaced in this copy."""
    html = PROTOTYPE.read_text(encoding="utf-8")
    start = html.index('<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js')
    end = html.index("</script>", start) + len("</script>")
    head = f"<script>{chart_js().replace('</script', '<\\/script')}</script><script>{given}</script>"
    html = html[:start] + head + html[end:]
    assert html.count(BOOT) == 1
    for old, new in MENDED:
        assert html.count(old) == 1, old
        html = html.replace(old, new)
    # Its own saved data, apart from the prototype's; opens signed in, on Market Rates.
    opening = (
        "(function(){DB.load();DB.data.ui.user='admin';DB.data.ui.role='super_admin';"
        + APPROVED
        + "DB.save();"
        "if(!location.hash)location.hash='market'})();"
    )
    screens = (HERE / "screens.js").read_text(encoding="utf-8")
    html = html.replace(BOOT, f"{screens}\n{opening}\n{BOOT}")
    assert html.count(", KEY = '") == 1
    return html.replace(", KEY = '", ", KEY = 'demo-")


def serve(app: Any, h: dict[str, str]) -> None:
    import uvicorn

    html = page("window.__LIVE=true").encode()
    signed_in = [(k.lower().encode(), v.encode()) for k, v in h.items()]

    async def front(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and not scope["path"].startswith("/api/"):
            kind = (b"content-type", b"text/html; charset=utf-8")
            await send({"type": "http.response.start", "status": 200, "headers": [kind]})
            await send({"type": "http.response.body", "body": html})
            return
        if scope["type"] == "http":
            scope = {**scope, "headers": [*scope["headers"], *signed_in]}
        await app(scope, receive, send)

    print(f"Live demo: http://127.0.0.1:{PORT}  (Ctrl+C stops it)", flush=True)
    uvicorn.run(front, host="127.0.0.1", port=PORT, log_level="warning")


def main() -> None:
    if sys.argv[1:] != ["live"] and not (len(sys.argv) == 3 and sys.argv[1] == "record"):
        raise SystemExit(__doc__)
    conftest._rebuild_database()
    box = SimulatedMessenger()
    app = conftest.create_app(
        extra_packages=conftest.EXTRA, messaging=Messaging(email=box, sms=box)
    )
    with TestClient(app) as cl:
        h = fill(app, cl)
        if sys.argv[1] == "record":
            kept = {"recorded_on": str(dt.date.today()), "answers": answers(cl, h)}
            data = json.dumps(kept, ensure_ascii=False, separators=(",", ":"))
            Path(sys.argv[2]).write_text(
                page("window.__REC=" + data.replace("<", "\\u003c")), encoding="utf-8"
            )
            print(f"{len(kept['answers'])} answers recorded in {sys.argv[2]}")
    if sys.argv[1] == "live":
        serve(app, h)


if __name__ == "__main__":
    main()
