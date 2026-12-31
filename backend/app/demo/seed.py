"""Fill an empty database with the invented company, once: `python -m app.demo.seed`.

Everything goes in through the API, as people would do it, so every module is connected to
the next one here for the same reason it is in real use. Only three things are written
straight to the tables: the first company and its people (nobody is there yet to invite
them), their modules, and older dates on some records, so that the screens show a history.
"""

from __future__ import annotations

import datetime as dt
import random
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.core.config import Environment, get_settings
from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.demo.people import COMPANY, PASSWORD, SELLERS, STAFF, Seller, email, seller_email

API = "/api/v1"
PAST = Path(__file__).with_name("past-purchases.csv")
PRICES = Path(__file__).with_name("prices")
FILLING = f"{COMPANY} (being filled)"
PDF = b"%PDF-1.4 invented document for the demonstration "
TODAY = dt.date.today()
LINKED_FROM = "2026-09-01"

# code, name, business model, client, place, contract value and budgeted months, departments
PROJECTS = (
    ("EPC-001", "Dahej Petrochemical Utilities Complex", "epc", "Coastal Petrochem Ltd",
     "Dahej", 1_850_000_000_00, 24, (("Civil", 4500), ("Mechanical", 3500), ("Electrical", 2000))),
    ("MFG-002", "Halol Press Line Expansion", "manufacturing_capex", None,
     "Halol", 640_000_000_00, 14, (("Production", 7000), ("Maintenance", 3000))),
    ("CIV-003", "Vadodara Ring Road, Package 4", "civil_infrastructure", "State Roads Department",
     "Vadodara", 960_000_000_00, 30, (("Structures", 6000), ("Pavement", 4000))),
)  # fmt: skip
# code, description, unit, category, HSN, project, tender rate, CAPEX rate, quantity, market
# benchmark, the official index it follows
ITEMS = {
    i[0]: i
    for i in (
        ("STL-001", "Structural steel sections, ISMB / ISMC / angles", "MT", "Structural Steel", "7216", "EPC-001", 72000, 70500, 600, 69090, "1314040004"),  # noqa: E501
        ("STL-002", "TMT reinforcement bars Fe500D", "MT", "Reinforcement Steel", "7214", "EPC-001", 61500, 60000, 900, 58800, "1314040000"),  # noqa: E501
        ("CEM-001", "OPC 53 grade cement (50 kg bag)", "Bag", "Cement", "2523", "EPC-001", 395, 385, 40000, 377.3, "1313050003"),  # noqa: E501
        ("CEM-002", "PPC cement for pavement (50 kg bag)", "Bag", "Cement", "2523", "CIV-003", 372, 362, 60000, 355, "1313050003"),  # noqa: E501
        ("STL-003", "TMT reinforcement bars Fe550", "MT", "Reinforcement Steel", "7214", "CIV-003", 63200, 61500, 1400, 60300, "1314040000"),  # noqa: E501
        ("CAB-001", "LT power cable XLPE, Aluminium, 3.5C x 240 sq.mm", "m", "Cables & Conductors", "8544", "EPC-001", 1210, 1180, 12000, 1156.4, "1317040001"),  # noqa: E501
        ("PIP-001", "CS seamless pipe API 5L Gr.B, 8 inch Sch 40", "m", "Piping & Fittings", "7304", "EPC-001", 4150, 4050, 2500, 4060, None),  # noqa: E501
        ("VLV-001", "Gate valve 6 inch, Class 150, WCB body, flanged", "Nos", "Valves", "8481", "EPC-001", 38500, 37000, 120, 36600, None),  # noqa: E501
        ("CU-002", "Copper earthing strip 25 x 3 mm", "kg", "Aluminium & Copper", "7407", "EPC-001", 820, 800, 6000, 784, "1314090001"),  # noqa: E501
        ("HSD-001", "High-speed diesel for DG sets and equipment", "L", "Fuel & Lubricants", "2710", "EPC-001", 92, 90, 120000, 88.2, "1202000005"),  # noqa: E501
        ("MSP-001", "MS plate 40 mm for press frame", "MT", "Structural Steel", "7208", "MFG-002", 74500, 73000, 180, 71540, None),  # noqa: E501
    )
}  # fmt: skip
SERVICES = (
    ("SRV-SHUT", "Shuttering and de-shuttering work", "sqm", "995421", "CIV-003", 500, 470, 9000),
    ("SRV-WELD", "Structural steel welding, site", "inch-m", "995468", "EPC-001", 185, 172, 24000),
    ("SRV-PAVE", "Laying of paver blocks with bedding", "sqm", "995428", "CIV-003", 640, 610, 12000),  # noqa: E501
)  # fmt: skip
CLAUSES = {
    "EPC-001": (
        ("Penalty", "Liquidated damages of 0.5% per week of delay, limited to 5%.", "high"),
        ("Payment", "Running bills are paid within 45 days of certification.", "medium"),
        ("Guarantee", "Performance bank guarantee of 10% valid till 12 months.", "medium"),
    ),
    "MFG-002": (
        ("Delivery", "The press foundation is handed over before the monsoon.", "high"),
        ("Warranty", "Plates and welds carry a warranty of 18 months.", "low"),
    ),
    "CIV-003": (
        ("Penalty", "A delay beyond the milestone costs 1% of its value per week.", "high"),
        ("Approved makes", "Cement and steel only from the makes listed in annexure C.", "medium"),
        ("Retention", "5% is kept from every running bill till 12 months after completion.", "low"),
        ("Payment", "The department pays within 30 days of the engineer's certificate.", "low"),
    ),
}
# What the Super Admin gave each person on top of their role's own rights.
SEES = (
    "projects.view materials.view services.view requisitions.view rfq.view quotations.view"
    " purchase_orders.view vendors.view market_rates.view "
)
RIGHTS = {
    "ceo": "projects.view_all requisitions.view_all rfq.view_all quotations.view_all"
    " purchase_orders.view_all history.view reporting.view reporting.reports.view capex.view"
    " payables.view invoices.view negotiation.view",
    "manager": "requisitions.raise rfq.create rfq.release quotations.award purchase_orders.cancel"
    " materials.manage services.manage vendors.manage reporting.import capex.view",
    "officer": "requisitions.raise rfq.create rfq.release materials.manage planner.manage",
    "project": "requisitions.raise capex.view reporting.view",
    "engineer": "requisitions.raise materials.manage",
    "site": "requisitions.raise",
    "store": "",
    "accounts": "reporting.view",
}
# How far each purchase has gone. code, quantity, lowest rate, GST, stage, days ago it began
BUYS = (
    ("CEM-001", 4000, 378, 2800, "paid", 74), ("HSD-001", 20000, 88.5, 1800, "paid", 66),
    ("STL-002", 120, 59900, 1800, "paid", 58), ("CEM-002", 9000, 354, 2800, "to pay", 45),
    ("STL-003", 150, 60900, 1800, "approve bill", 38), ("CEM-001", 8000, 368, 2800, "verify", 31),
    ("CU-002", 1500, 795, 1800, "received", 27), ("STL-001", 90, 69800, 1800, "arriving", 24),
    ("VLV-001", 40, 36400, 1800, "sent", 20), ("PIP-001", 600, 4010, 1800, "ordered", 17),
    ("MSP-001", 60, 72900, 1800, "approve award", 14), ("STL-002", 200, 60600, 1800, "bargain", 11),
    ("CAB-001", 3000, 1165, 1800, "compare", 9), ("CEM-002", 12000, 358, 2800, "compare", 8),
    ("STL-001", 150, 70100, 1800, "one quote", 6), ("VLV-001", 24, 0, 1800, "asked", 4),
    ("HSD-001", 30000, 0, 1800, "approved", 3), ("PIP-001", 420, 0, 1800, "approve", 2),
    ("STL-003", 260, 0, 1800, "approve", 1), ("CU-002", 900, 0, 1800, "refused", 5),
    ("CEM-001", 6000, 0, 2800, "draft", 0),
)  # fmt: skip
STAGES = (
    "draft", "refused", "approve", "approved", "asked", "one quote", "compare", "bargain",
    "approve award", "ordered", "sent", "arriving", "received", "verify", "approve bill",
    "to pay", "paid",
)  # fmt: skip


def day(n: int) -> str:
    return (TODAY + dt.timedelta(days=n)).isoformat()


def gstin(company: str, state: str) -> tuple[str, str]:
    """A well-formed number for a company that does not exist (its check digit is right)."""
    from app.integrations.tax_identity import gstin_check_digit

    pick = random.Random(company)  # noqa: S311 - the same made-up number every time
    letters = "".join(pick.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(5))
    pan = f"{letters[:3]}C{letters[4]}{pick.randrange(10000):04d}F"
    code = {"Gujarat": "24", "Maharashtra": "27", "Rajasthan": "08"}.get(state, "24")
    first = f"{code}{pan}1Z"
    return first + gstin_check_digit(first), pan


class Filler:
    """Makes the calls, and remembers who is who."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.who: dict[str, dict[str, str]] = {}
        self.ids: dict[str, str] = {}

    def call(self, who: str, method: str, path: str, **kw: Any) -> Any:
        self.client.cookies.clear()
        r = self.client.request(method, f"{API}/{path}", headers=self.who.get(who, {}), **kw)
        if r.status_code >= 300:
            raise SystemExit(f"{who}: {method} {path}: {r.status_code} {r.text[:600]}")
        return r.json() if r.content and "json" in r.headers["content-type"] else None

    def post(self, who: str, path: str, **body: Any) -> Any:
        return self.call(who, "POST", path, json=body)

    def put(self, who: str, path: str, **body: Any) -> Any:
        return self.call(who, "PUT", path, json=body)

    def sign_in(self, key: str, address: str) -> None:
        got = self.post("", "auth/login", identifier=address, password=PASSWORD)
        self.who[key] = {"Authorization": f"Bearer {got['token']}"}


def deliver() -> None:
    from app.platform.relay.public import drain

    drain()


# -- the company, its people and its vendors --------------------------------------------------


def company(f: Filler) -> uuid.UUID:
    from app.cli import bootstrap_platform
    from app.core.registry_state import get_registry
    from app.platform.identity.public import VerifiedContact, create_user

    platform, org = bootstrap_platform("GoXL"), uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisations (id, kind, name, status)"
                " VALUES (:i, 'buyer', :n, 'active')"
            ),
            {"i": org, "n": FILLING},
        )
        number, pan = gstin(COMPANY, "Gujarat")
        conn.execute(
            text(
                "INSERT INTO organisation_profiles (org_id, org_kind, legal_name, gstin, pan,"
                " gstin_status, pan_status) VALUES (:o, 'buyer', :n, :g, :p, 'valid', 'valid')"
            ),
            {"o": org, "n": f"{COMPANY} Pvt Ltd", "g": number, "p": pan},
        )
        conn.execute(
            text("INSERT INTO organisation_settings (org_id, business_model) VALUES (:o, 'epc')"),
            {"o": org},
        )
        for capability in get_registry().capabilities:
            conn.execute(
                text(
                    "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                    " VALUES (:o, :c, 'demo') ON CONFLICT DO NOTHING"
                ),
                {"o": org, "c": capability},
            )
    people = [(org, OrgKind.BUYER, p.key, p.name, email(p), p.role) for p in STAFF]
    # Stores need both; only these two are not shown on the sign-in page.
    people.append(
        (
            org,
            OrgKind.BUYER,
            "keeper",
            "Jignesh Parmar",
            "keeper@narmada.example",
            "store_in_charge",
        )
    )
    for of, kind, key, name, address, role in people:
        with tenant_session(org_id=of, org_kind=kind) as db:
            f.ids[key] = str(
                create_user(
                    db,
                    org_id=of,
                    full_name=name,
                    password=PASSWORD,
                    verified=VerifiedContact("email", address),
                )
            )
        with owner_engine().begin() as conn:
            conn.execute(
                text("INSERT INTO user_roles (org_id, user_id, role_code) VALUES (:o, :u, :r)"),
                {"o": of, "u": f.ids[key], "r": role},
            )
        f.sign_in(key, address)
    f.ids["platform"] = str(platform)
    f.call(
        "admin",
        "PATCH",
        "organisation/profile",
        json={
            "address": "4th floor, Riverfront House, Race Course Road",
            "city": "Vadodara",
            "state": "Gujarat",
            "employees": 420,
            "purchase_team_size": 9,
            "sites": 3,
            "contact_name": "Anita Rao",
            "contact_email": "admin@narmada.example",
        },
    )
    f.call(
        "admin",
        "PATCH",
        "organisation/rules",
        json={"company_size": "medium", "business_model": "epc", "min_quotations": 2},
    )
    for key, rights in RIGHTS.items():
        f.put("admin", f"access/users/{f.ids[key]}/overrides", grant=(SEES + rights).split())
    return org


def projects(f: Filler) -> None:
    for code, name, model, client, place, value, months, departments in PROJECTS:
        draft = f.post(
            "admin",
            "capex/drafts",
            code=code,
            name=name,
            business_model=model,
            client=client,
            contract_value_paise=value,
            duration_months=months,
            start_date=day(-160),
            state="Gujarat",
            location=place,
            target_saving_bp=300,
        )["id"]
        boq = [(i[0], i[1], i[2], "material", i[6], i[8]) for i in ITEMS.values() if i[5] == code]
        boq += [(x[0], x[1], x[2], "service", x[5], x[7]) for x in SERVICES if x[4] == code]
        for item, what, unit, kind, rate, planned in boq:
            f.post(
                "admin",
                f"capex/drafts/{draft}/lines",
                description=what,
                uom=unit,
                tender_rate_paise=round(rate * 100),
                quantity=str(planned),
                line_type=kind,
                item_code=item,
            )
        f.put(
            "admin",
            f"capex/drafts/{draft}/departments",
            departments=[{"name": n, "capex_share_bp": s} for n, s in departments],
        )
        p = f.ids[code] = f.post("admin", f"capex/drafts/{draft}/create")["project_id"]
        deliver()
        for kind, quote, risk in CLAUSES[code]:
            f.post(
                "admin",
                f"capex/projects/{p}/tender/conditions",
                kind=kind,
                quoted_text=quote,
                risk=risk,
            )
        for person in STAFF:
            if person.role not in ("super_admin", "ceo"):
                f.post(
                    "admin",
                    f"projects/{p}/team",
                    user_id=f.ids[person.key],
                    project_role=person.role,
                )
        kind = "Raw material store" if model == "manufacturing_capex" else "Site store"
        f.ids[f"store {code}"] = f.post(
            "admin",
            "inventory/stores",
            project_id=p,
            name=f"{place} main store",
            kind=kind,
            manager_user_id=f.ids["store"],
            in_charge_user_id=f.ids["keeper"],
        )["id"]
    small, large = 50_00_000_00, None
    f.put(
        "admin",
        "approvals/rules/requisition",
        bands=[{"up_to_paise": None, "steps": ["project_manager"]}],
    )
    f.put(
        "admin",
        "approvals/rules/order",
        bands=[
            {"up_to_paise": small, "steps": ["project_manager"]},
            {"up_to_paise": large, "steps": ["project_manager", "ceo"]},
        ],
    )


def masters(f: Filler) -> None:
    groups: dict[str, str] = {}
    for code, what, unit, group, hsn, *_, index in ITEMS.values():
        if group not in groups:
            short = "".join(w[0] for w in re.findall(r"\w+", group)) + str(len(groups) + 1)
            made = f.post("admin", "materials/categories", code=short.upper(), name=group)
            groups[group] = made["id"]
        i = f.ids[code] = f.post(
            "admin",
            "materials/items",
            item_code=code,
            description=what,
            uom=unit,
            category_id=groups[group],
            hsn_code=hsn,
        )["id"]
        if index and f.ids.get("prices"):
            f.put("admin", f"market-rates/links/{i}", commodity_code=index, base_month=LINKED_FROM)
    civil = f.post("admin", "services/categories", code="CIV", name="Civil and site works")["id"]
    for code, what, unit, sac, *_ in SERVICES:
        f.ids[code] = f.post(
            "admin",
            "services/items",
            service_code=code,
            title=what,
            unit=unit,
            sac_code=sac,
            category_id=civil,
        )["id"]


def rates(f: Filler) -> None:
    """The rates the buyer set by hand, over those the tender's quantities brought."""
    for code, *_, project, tender, capex, planned, market, _index in ITEMS.values():
        line = f.put(
            "admin",
            f"materials/projects/{f.ids[project]}/items/{f.ids[code]}",
            tender_rate_paise=round(tender * 100),
            capex_rate_paise=round(capex * 100),
            benchmark_rate_paise=round(market * 100),
            approved_qty=str(planned),
        )
        f.ids[f"line {code}"] = line["id"]
    for code, _what, _unit, _sac, project, tender, capex, planned in SERVICES:
        f.put(
            "admin",
            f"services/projects/{f.ids[project]}/items/{f.ids[code]}",
            tender_rate_paise=tender * 100,
            capex_rate_paise=capex * 100,
            approved_qty=str(planned),
        )


def vendor(f: Filler, s: Seller, upto: str = "approved") -> None:
    """Registers itself, is invited, checked by one person and approved by another."""
    asked = f.post("", "auth/otp/request", channel="email", destination=seller_email(s))
    sent = f.client.app.state.messaging.email.sent[-1].body
    code = re.search(r"\b(\d{6})\b", sent)
    assert code, sent
    ticket = f.post("", "auth/otp/verify", challenge_id=asked["challenge_id"], code=code.group(1))
    number, pan = gstin(s.company, s.state)
    made = f.post(
        "",
        "vendors/register",
        signup_ticket=ticket["signup_ticket"],
        full_name=s.contact,
        password=PASSWORD,
        vendor={
            "legal_name": s.company,
            "gstin": number,
            "pan": pan,
            "vendor_kind": s.kind,
            "vendor_type": s.trade,
            "product_categories": list(s.categories),
            "city": s.city,
            "state": s.state,
            "contact_name": s.contact,
            "contact_email": seller_email(s),
        },
    )
    f.ids[s.key] = made["org_id"]
    f.sign_in(s.key, seller_email(s))
    for kind in ("gst_certificate", "pan_card"):
        f.ids[f"{s.key} {kind}"] = f.call(
            s.key,
            "POST",
            "vendors/me/documents",
            data={"doc_type": kind},
            files={"file": (f"{kind}.pdf", PDF + uuid.uuid4().bytes, "application/pdf")},
        )["id"]
    rel = f.ids[f"rel {s.key}"] = f.post(
        "admin", "vendors/relationships", gstin=number, categories=list(s.categories)
    )["id"]
    if upto == "invited":
        return
    f.post(s.key, f"vendors/me/relationships/{rel}/accept")
    if upto == "to check":
        return
    for kind in ("gst_certificate", "pan_card"):
        f.post(
            "manager", f"vendors/relationships/{rel}/documents/{f.ids[f'{s.key} {kind}']}/accept"
        )
    f.post("manager", f"vendors/relationships/{rel}/check/mark_checked")
    if upto == "to approve":
        return
    f.post("admin", f"vendors/relationships/{rel}/approve")
    account = f.post(
        s.key,
        "vendors/me/bank-accounts",
        account_holder=s.company,
        bank_name="State Bank of India",
        branch=s.city,
        ifsc="SBIN0001234",
        account_type="current",
        account_number=str(10**11 + len(f.ids)),
    )["id"]
    cheque = f.call(
        s.key,
        "POST",
        "vendors/me/documents",
        data={"doc_type": "cancelled_cheque", "bank_account_id": account},
        files={"file": ("cheque.pdf", PDF + uuid.uuid4().bytes, "application/pdf")},
    )
    f.post("admin", f"vendors/relationships/{rel}/documents/{cheque['id']}/accept")
    f.post("admin", f"vendors/relationships/{rel}/bank-accounts/{account}/verify")


# -- buying -----------------------------------------------------------------------------------


def approve(f: Filler, request: str) -> None:
    """Whoever each step waits for, until it is through."""
    turn = {
        "project_manager": "project",
        "ceo": "ceo",
        "super_admin": "admin",
        "accounts_finance": "accounts",
        "procurement_manager": "manager",
        "engineering_head": "engineer",
    }
    while (now := f.call("admin", "GET", f"approvals/{request}"))["status"] == "pending":
        step = next(s for s in now["steps"] if s["status"] == "pending")
        f.post(turn[step["role"]], f"approvals/{request}/approve", comment="Checked and approved")
    deliver()


def sellers_of(code: str) -> list[Seller]:
    return [s for s in SELLERS if ITEMS[code][3] in s.categories and s.key != "nirman"][:3]


def buy(f: Filler, code: str, qty: int, rate: float, gst: int, stage: str, ago: int) -> None:
    """One purchase, taken as far as `stage`."""
    reached = STAGES.index(stage)

    def upto(name: str) -> bool:
        return reached >= STAGES.index(name)

    project = ITEMS[code][5]
    r = f.post(
        "site",
        "requisitions",
        project_id=f.ids[project],
        kind="material",
        item_id=f.ids[code],
        quantity=str(qty),
        required_by=day(12 if stage == "approved" else 35 - ago // 2),
        priority=("critical" if stage == "approved" else "urgent" if ago % 3 == 0 else "normal"),
        estimated_rate_paise=round(ITEMS[code][7] * 100),
        stock_justification="Stock at site covers less than a week",
        location="Main work front",
    )["id"]
    f.ids[f"req {code} {stage}"] = r
    older("requisitions", "created_at", r, ago)
    if stage == "draft":
        return
    f.post("site", f"requisitions/{r}/submit")
    asked = f.call("admin", "GET", f"requisitions/{r}")["approval_request_id"]
    older("approval_requests", "created_at", asked, ago)
    if stage == "refused":
        f.post("project", f"approvals/{asked}/reject", comment="Use the strip already in the store")
        deliver()
        return
    if stage == "approve":
        return
    approve(f, asked)
    older("requisitions", "decided_at", r, ago - 1)
    if stage == "approved":
        return
    asked_to = sellers_of(code)
    rfq = f.post(
        "officer",
        "rfq",
        requisition_id=r,
        quotation_deadline=day(10),
        vendor_org_ids=[f.ids[s.key] for s in asked_to],
    )["id"]
    f.post("officer", f"rfq/{rfq}/release")
    older("rfqs", "created_at", rfq, ago - 2)
    older("rfqs", "released_at", rfq, ago - 3)
    if stage == "asked":
        return
    for n, s in enumerate(asked_to[:1] if stage == "one quote" else asked_to):
        quote = f.post(
            s.key,
            f"quotations/rfqs/{rfq}/quote",
            basic_rate_paise=round(rate * (1 + 0.027 * n) * 100),
            gst_bp=gst,
            delivery_days=10 + 6 * n,
            validity_days=45,
            credit_days=30 + 15 * n,
            advance_bp=0,
            technical_compliance="compliant" if n < 2 else "deviation",
            freight_paise=[0, 2_500_00, 0][n],
            remarks=["", "Rate firm for 45 days", ""][n] or None,
        )
        older("quotations", "submitted_at", quote["id"], ago - 4 - n)
    if not upto("bargain"):
        return
    if stage == "bargain" or code == "STL-002":
        deal(f, rfq, asked_to, rate, ago, finish=stage != "bargain")
        if stage == "bargain":
            return
    quotes = f.call("manager", "GET", f"quotations/rfqs/{rfq}/comparison")["quotes"]
    best = next(q for q in quotes if q["rank"] == 1)
    short = {"below_min_quotes_reason": "Only two makers are approved"} if len(quotes) < 3 else {}
    award = f.post("manager", f"quotations/rfqs/{rfq}/award", quotation_id=best["id"], **short)
    older("quotation_awards", "decided_at", award["id"], ago - 8)
    if stage == "approve award":
        return
    approve(f, award["approval_id"])
    po = next(p for p in f.call("admin", "GET", "purchase-orders") if p["award_id"] == award["id"])
    older("purchase_orders", "issued_at", po["id"], ago - 9)
    if stage in ("sent", "arriving"):  # these two are late
        older("purchase_orders", "delivery_due", po["id"], ago - 9)
    seller = next(k for k in (s.key for s in asked_to) if f.ids[k] == str(po["vendor_org_id"]))
    if not upto("sent"):
        return
    f.post(seller, f"purchase-orders/vendor/{po['id']}/acknowledge")
    f.post(
        seller,
        f"purchase-orders/vendor/{po['id']}/dispatch",
        dispatched_on=day(-max(ago - 14, 0)),
        reference=f"LR-{po['number'][-4:]}",
    )
    if not upto("arriving"):
        return
    came = qty // 2 if stage == "arriving" else qty
    arrived = -max(ago - 17, 0)
    challan = f.call(
        "store",
        "POST",
        f"receiving/orders/{po['id']}/challans",
        data={
            "challan_no": f"CH-{po['number'][-4:]}",
            "challan_date": day(arrived),
            "qty": str(came),
            "store_id": f.ids[f"store {project}"],
            "vehicle_no": "GJ06AB1234",
        },
        files={"file": ("challan.pdf", PDF, "application/pdf")},
    )
    if stage == "arriving":
        return
    grn = f.post("store", f"receiving/challans/{challan['id']}/grn", qty_received=str(came))
    if stage == "received":  # the project manager still has to confirm it
        return
    f.post("project", f"receiving/grns/{grn['id']}/confirm", remarks="Counted and checked")
    deliver()
    detail = f.call("admin", "GET", f"purchase-orders/{po['id']}")["lines"][0]
    bill = f.post(
        seller,
        f"invoices/me/orders/{po['id']}",
        invoice_no=f"{seller[:3].upper()}/{ago + 100}",
        invoice_date=day(arrived),
        lines=[{"line_ref": 1, "qty": str(came), "rate_paise": detail["basic_rate_paise"]}],
    )
    if stage == "verify":
        return
    checked = f.post("accounts", f"invoices/{bill['id']}/verify")
    if checked["status"] != "verified":
        raise SystemExit(f"{code}: the bill did not match: {checked['match_issues']}")
    if stage == "approve bill":
        return
    if checked.get("payment_request_id"):
        approve(f, checked["payment_request_id"])
    if stage == "to pay":
        return
    f.post(
        "accounts",
        f"invoices/{bill['id']}/pay",
        paid_on=day(-max(ago - 40, 0)),
        mode="neft",
        utr=f"SBIN{ago:03d}26{len(f.ids):05d}",
    )


def deal(f: Filler, rfq: str, asked: list[Seller], rate: float, ago: int, *, finish: bool) -> None:
    """A round of negotiation: sealed bids, and where `finish`, the agreed rate."""
    firms = [f.ids[s.key] for s in asked]
    n = f.post("officer", "negotiations", rfq_id=rfq, vendor_org_ids=firms)["id"]
    f.post("engineer", f"negotiations/{n}/approve-technical")
    f.post("manager", f"negotiations/{n}/approve-commercial")
    f.post(
        "manager",
        f"negotiations/{n}/rounds",
        kind="sealed",
        deadline_hours=72,
        vendor_org_ids=firms,
        target_note="Please match last month's rate",
    )
    for k, s in enumerate(asked if finish else asked[:1]):
        mine = f.call(s.key, "GET", "negotiations/me/requests")["requests"]
        turn = mine[0]["round_id"]
        f.post(
            s.key,
            f"negotiations/me/rounds/{turn}/bid",
            basic_rate_paise=round(rate * (0.982 + 0.02 * k) * 100),
        )
    if finish:
        f.post("manager", f"negotiations/{n}/finalise", vendor_org_id=firms[0])
        older("negotiations", "finalised_at", n, ago - 8)
    older("negotiations", "proposed_at", n, ago - 6)


def older(table: str, column: str, row: str, days: int) -> None:
    """The record is made now; the story says it was made `days` ago."""
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                f"UPDATE {table} SET {column} = {column} - make_interval(days => :d)"  # noqa: S608
                " WHERE id = :i"
            ),
            {"d": max(days, 0), "i": row},
        )


# -- the other modules ------------------------------------------------------------------------


def services(f: Filler) -> None:
    f.put("admin", "service-orders/standards", tds_section="194C_company", retention_bp=500)

    def order(title: str, site: str, code: str, qty: int, rate: int, upto: str) -> None:
        project = next(s[4] for s in SERVICES if s[0] == code)
        o = f.post(
            "officer",
            "service-orders",
            vendor_org_id=f.ids["nirman"],
            title=title,
            site=site,
            project_id=f.ids[project],
            gst_bp=1800,
            pay_days=30,
            start_date=day(-30),
            end_date=day(60),
            scope="As per drawing and site order",
            lines=[{"item_id": f.ids[code], "qty": str(qty), "rate_paise": rate * 100}],
        )
        if upto == "draft":
            return
        sent = f.post("officer", f"service-orders/{o['id']}/submit")
        if upto == "approve":
            return
        if sent["status"] == "pending_approval":
            approve(f, sent["approval_request_id"])
        o = f.post("officer", f"service-orders/{o['id']}/release")
        f.post("nirman", f"service-orders/me/orders/{o['id']}/acknowledge")
        line = o["lines"][0]["id"]
        for n, done in enumerate((qty // 4, qty // 5)):
            bill = f.post(
                "nirman",
                f"service-orders/me/orders/{o['id']}/ra-bills",
                bill_date=day(-14 + 10 * n),
                quantities={line: str(done)},
                note=f"Running bill {n + 1}",
            )
            if n == 0:
                f.post(
                    "site", f"service-orders/ra-bills/{bill['id']}/certify", note="Measured at site"
                )
                f.post("project", f"service-orders/ra-bills/{bill['id']}/approve")

    order("Shuttering for piers P4 to P9", "Pier P4-P9", "SRV-SHUT", 2400, 455, "bills")
    order("Structural welding, pipe rack", "Pipe rack", "SRV-WELD", 6000, 168, "approve")
    order("Paver blocks, service road", "Service road", "SRV-PAVE", 3000, 598, "draft")


def stock(f: Filler) -> None:
    main = f.ids["store EPC-001"]
    for code, what, unit, rate, least, opening in (
        ("PPE-010", "Safety helmet with chin strap", "Nos", 240, 60, 150),
        ("PPE-014", "Safety shoes, size 9", "Pair", 640, 40, 32),
        ("CON-021", "Welding electrode E7018, 3.15 mm", "kg", 165, 300, 220),
        ("CON-033", "Cutting disc 14 inch", "Nos", 92, 100, 640),
    ):
        i = f.post(
            "store",
            "inventory/stock",
            store_id=main,
            item_code=code,
            description=what,
            uom=unit,
            rate_paise=rate * 100,
            min_qty=str(least),
            opening_qty=str(opening),
        )
        f.post(
            "store",
            f"inventory/stock/{i['id']}/issue",
            qty=str(opening // 5),
            party="Civil department",
            reference="Issue slip",
        )
    for name, kind, project, cost, bought in (
        ("Concrete batching plant 60 cum/hr", "Construction Equipment", "CIV-003", 98_00_000, -520),
        ("Crawler crane 80 T", "Construction Equipment", "EPC-001", 2_65_00_000, -800),
        ("DG set 250 kVA", "Plant & Machinery", "EPC-001", 21_50_000, -430),
        ("Site pick-up vehicle", "Vehicles", "MFG-002", 9_80_000, -260),
    ):
        f.post(
            "admin",
            "inventory/assets",
            name=name,
            asset_class=kind,
            project_id=f.ids[project],
            store_id=f.ids[f"store {project}"],
            purchase_date=day(bought),
            cost_paise=cost * 100,
            custodian="Site team",
        )
    for name, qty, unit, cost, uses in (
        ("Aluminium formwork panel 600 x 2400", 420, "Nos", 5200, 120),
        ("Adjustable steel props 3.5 m", 350, "Nos", 780, 100),
    ):
        lot = f.post(
            "admin",
            "inventory/reusable",
            name=name,
            project_id=f.ids["CIV-003"],
            store_id=f.ids["store CIV-003"],
            qty=str(qty),
            uom=unit,
            unit_cost_paise=cost * 100,
            max_uses=uses,
        )
        f.post("admin", f"inventory/reusable/{lot['id']}/cycle", cycles=9, damaged_qty="4")


def planning(f: Filler) -> None:
    for code, qty, on_site, lead in (
        ("CAB-001", 4000, 24, 21),
        ("STL-001", 180, 40, 25),
        ("PIP-001", 800, 55, 30),
        ("STL-003", 300, 12, 18),
        ("CEM-002", 15000, 30, 7),
        ("MSP-001", 70, 65, 28),
    ):
        f.post(
            "officer",
            f"planner/projects/{f.ids[ITEMS[code][5]]}/items",
            project_line_id=f.ids[f"line {code}"],
            quantity=str(qty),
            needed_on_site=day(on_site),
            lead_time_days=lead,
        )
    f.put(
        "admin",
        f"materials/projects/{f.ids['CIV-003']}/items/{f.ids['CEM-001']}",
        tender_rate_paise=395_00,
        capex_rate_paise=382_00,
        benchmark_rate_paise=377_30,
        approved_qty="24000",
    )
    f.post(
        "admin",
        "bulk-orders",
        item_id=f.ids["CEM-001"],
        vendor_org_id=f.ids["shakti"],
        reference_project_id=f.ids["EPC-001"],
        quantity="20000",
        rate_paise=36600,
        gst_bp=2800,
        credit_days=30,
        valid_till=day(150),
        call_off_notice_days=5,
        allocations=[
            {"project_id": f.ids[p], "store_id": f.ids[f"store {p}"], "quantity": q}
            for p, q in (("EPC-001", "9000"), ("CIV-003", "11000"))
        ],
    )
    draft = f.post(
        "admin",
        "capex/drafts",
        business_model="epc",
        code="EPC-004",
        name="Vapi Effluent Treatment Plant",
        client="Vapi Green Works",
        contract_value_paise=420_000_000_00,
        duration_months=18,
        start_date=day(30),
        state="Gujarat",
        location="Vapi",
        target_saving_bp=700,
    )["id"]
    for what, unit, rate, qty, kind in (
        ("TMT bar Fe500D", "MT", 62000, 320, "material"),
        ("OPC 53 cement", "Bag", 396, 18000, "material"),
        ("HDPE pipe 315 mm PN10", "m", 2150, 4200, "material"),
        ("RCC shuttering", "sqm", 505, 6400, "service"),
    ):
        f.post(
            "admin",
            f"capex/drafts/{draft}/lines",
            description=what,
            uom=unit,
            tender_rate_paise=rate * 100,
            quantity=str(qty),
            line_type=kind,
        )


def accounts(f: Filler) -> None:
    f.post(
        "accounts",
        "payables/opening-balances",
        vendor_org_id=f.ids["himalaya"],
        amount_paise=6_40_000_00,
        direction="we_owe",
        as_on=day(-120),
        note="Carried over",
    )
    for firm, no, what, amount, late in (
        ("aravali", "ARV/88", "Cable jointing kits", 1_84_500, -52),
        ("petro", "GPD/412", "Diesel, July top-up", 3_12_000, -18),
        ("nirman", "NSC/19", "Hire of props", 96_000, 6),
    ):
        f.post(
            "accounts",
            "payables/bills",
            vendor_org_id=f.ids[firm],
            invoice_no=no,
            invoice_date=day(late - 30),
            due_date=day(late),
            amount_paise=amount * 100,
            description=what,
            gst_rate_bp=1800,
            project_id=f.ids["EPC-001"],
        )


def government_file(url: str) -> bytes:
    """The government's own two files, kept here as downloaded on 31 December 2026, so that a
    demonstration does not depend on its website. The daily job looks there for newer ones."""
    from app.modules.market_rates.fetch import HISTORY_PAGE_URL, PAGE_URL

    page = {
        PAGE_URL: "/indx_download_2223/wpi_monthly_index_202612.xlsx",
        HISTORY_PAGE_URL: "/indx_download_1112/monthly_index_202606.xls",
    }.get(url)
    if page:
        return f'<a href="{page}">Monthly Index</a>'.encode()
    return (PRICES / url.rsplit("/", 1)[-1]).read_bytes()


def prices(f: Filler) -> None:
    """The company's own past purchases, and the government's price index."""
    f.call(
        "admin",
        "POST",
        "reporting/history/import",
        data={"confirm": "true"},
        files={"file": ("past-purchases.csv", PAST.read_bytes(), "text/csv")},
    )
    from app.modules.market_rates.fetch import fetch_and_load

    platform = uuid.UUID(f.ids["platform"])
    with tenant_session(org_id=platform, org_kind=OrgKind.PLATFORM) as db:
        done = fetch_and_load(db, org_id=platform, get=government_file)
    if done["history"]["status"] != "loaded":
        raise RuntimeError(f"the older government prices did not load: {done['history']}")
    f.ids["prices"] = done["last_month"]
    print("Government prices up to", f.ids["prices"])


def main() -> int:
    settings = get_settings()
    if settings.environment is Environment.PRODUCTION or not settings.demo:
        print("Only for a demonstration: set GOXL_DEMO=true (never in production).")
        return 1
    if settings.email_provider != "simulated":
        print("The invented vendors have invented addresses: use GOXL_EMAIL_PROVIDER=simulated.")
        return 1
    with owner_engine().connect() as conn:
        names = set(conn.execute(text("SELECT name FROM organisations")).scalars())
    if COMPANY in names:
        print("The demonstration is already filled; nothing was changed.")
        return 0
    if names:
        print("This database is not empty, or an earlier filling stopped half-way. Give a new one.")
        return 1

    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(), base_url="https://demo.invalid") as client:
        f = Filler(client)
        org = company(f)
        prices(f)
        masters(f)
        projects(f)
        rates(f)
        for n, s in enumerate(SELLERS):
            vendor(f, s)
            print("Vendor", n + 1, s.company)
        for waiting, name, person, upto in (
            ("zenith", "Zenith Pumps Works", "Leela Nair", "to check"),
            ("vertex", "Vertex Fasteners", "Arun Pillai", "to approve"),
            ("coastal", "Coastal Paints & Coatings", "Rita Fernandes", "invited"),
        ):
            vendor(
                f,
                Seller(
                    waiting,
                    name,
                    person,
                    "Surat",
                    "Gujarat",
                    "material_supplier",
                    "trader",
                    ("Pumps",),
                ),
                upto,
            )
        for purchase in BUYS:
            buy(f, *purchase)
            print("Purchase", *purchase)
        services(f)
        stock(f)
        planning(f)
        accounts(f)
        deliver()
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE organisations SET name = :n WHERE id = :i"), {"n": COMPANY, "i": org}
        )
    print("Filled:", COMPANY)
    return 0


if __name__ == "__main__":
    sys.exit(main())
