"""Fill an empty database with the invented companies, once: `python -m app.demo.seed`.

They are the reference prototype's three kinds of company: `meridian.json` holds the records
of their projects, with every date as days from today, so that its screens and ours show the
same figures on any day. Each company gets the records of its own projects.

Everything goes in through the API, as people would do it, so every module is connected to
the next one here for the same reason it is in real use. Only these are written
straight to the tables: the first company and its people (nobody is there yet to invite
them), their modules, the prototype's own record numbers, and older dates, so that the
screens show a history.
"""

from __future__ import annotations

import datetime as dt
import json
import random
import re
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.core.config import Environment, get_settings
from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.demo import tender
from app.demo.people import (
    COMPANY,
    EPC,
    FIRMS,
    GEN,
    JAMNAGAR,
    MFG,
    PASSWORD,
    PUNE,
    SELLERS,
    STORY,
    Firm,
    Seller,
    email,
    passwords,
    seller_email,
)

API = "/api/v1"
PAST = Path(__file__).with_name("past-purchases.csv")
PRICES = Path(__file__).with_name("prices")
PDF = b"%PDF-1.4 invented document for the demonstration "
TODAY = dt.date.today()
YEAR = (TODAY - dt.timedelta(days=30)).year  # when most of the story happened: its numbers
LINKED_FROM = "2026-09-01"

# The official index each of these follows.
INDEX = {
    "STL-001": "1314040004", "STL-002": "1314040000", "CEM-001": "1313050003",
    "CEM-002": "1313050003", "CAB-001": "1317040001", "CU-002": "1314090001",
    "HSD-001": "1202000005",
}  # fmt: skip
GST = {"Cement": 2800}
UNIT = {"m\u00b3": "cum", "m\u00b2": "sqm"}
MARKS = {"Full": "compliant", "Partial": "deviation", "Non-compliant": "non_compliant"}
# What the Super Admin gave each person on top of their role's own rights.
SEES = (
    "projects.view materials.view services.view requisitions.view rfq.view quotations.view"
    " purchase_orders.view vendors.view market_rates.view "
)
RIGHTS = {
    "ceo": "projects.view_all requisitions.view_all rfq.view_all quotations.view_all"
    " purchase_orders.view_all history.view reporting.view reporting.reports.view capex.view"
    " payables.view invoices.view negotiation.view workflow.view_all",
    "procurement_manager": "history.view requisitions.raise rfq.create rfq.release quotations.award"
    " purchase_orders.cancel materials.manage services.manage vendors.manage reporting.import"
    " capex.view",
    "procurement_officer": "requisitions.raise rfq.create rfq.release quotations.award"
    " materials.manage planner.manage",
    "project_manager": "requisitions.raise capex.view reporting.view"
    " reporting.reports.view history.view",
    "engineering_head": "requisitions.raise materials.manage",
    "engineer_in_charge": "requisitions.raise",
    "department_head": "requisitions.raise",
    "store_manager": "requisitions.raise",
    "accounts_finance": "reporting.view history.view",
}
# A store in-charge opens the orders of their own project, and little else.
ONLY = {"store_in_charge": "purchase_orders.view"}
# Who takes a project role's turn, on each project.
ON = {
    EPC: {"project_manager": "project", "site": "site", "store": "store"},
    MFG: {"project_manager": "neha", "site": "meenal", "store": "imran"},
    GEN: {"project_manager": "project", "site": "site", "store": "store"},
}
ON |= {JAMNAGAR: ON[EPC], PUNE: ON[MFG]}
# Who manages each store, and who takes material in there. The other stores say so themselves.
KEEPERS = {
    "Dahej Site Store 1": ("store", "mahesh"),
    "Dahej Site Yard A": ("kiran", "chirag"),
    "Dahej Pipe Fab Shop": ("kiran", ""),
    "EPC-001 \u2013 Site Office": ("hetal", ""),
    "EPC-001 \u2013 Service Desk": ("jignesh", ""),
    "Halol Plant Store": ("imran", "imtiyaz"),
    "Halol Plant \u2013 Bay 4": ("sanjay", "dhaval"),
    "MFG-002 \u2013 Site Office": ("poojam", ""),
    "MFG-002 \u2013 Plant Service Desk": ("naresh", ""),
}
TURN = {
    "ceo": "ceo", "super_admin": "admin", "accounts_finance": "accounts",
    "procurement_manager": "manager", "engineering_head": "engineer",
}  # fmt: skip
CHAIN = ["engineering_head", "procurement_manager", "accounts_finance", "project_manager"]
# How long each stage of a purchase took, in days: the averages the prototype shows.
STAGE_DAYS = {"approval": 1.6, "vendors": 1.2, "sending": 0.5, "quotes": 6.8}
COMPARING, TALKING, ORDERING = 0.3, 3.1, 2.4
# These requisitions are dated a little differently, so that those averages come out and the
# lists keep the prototype's order.
RAISED = {
    "REQ-EPC-0039": -56.5, "REQ-MFG-0013": -46.5,
    "REQ-EPC-0046": -2.5, "REQ-EPC-0048": -2.6, "REQ-MFG-0011": -2.7,
    "REQ-EPC-0052": -2.4, "REQ-EPC-0053": -2.35, "REQ-EPC-0054": -2.3, "REQ-EPC-0055": -2.25,
}  # fmt: skip


def day(n: float) -> str:
    return (TODAY + dt.timedelta(days=round(n))).isoformat()


def paise(rupees: float) -> int:
    return round(rupees * 100)


def number(written: str) -> str:
    """The prototype's record number, in the story's year."""
    return written.replace("-2026-", f"-{YEAR}-")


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
    """Fills one company: makes the calls, and remembers who is who. `first` filled the company
    before it, whose vendors also sell to this one."""

    def __init__(self, client: Any, firm: Firm, first: Filler | None = None) -> None:
        self.client, self.firm, self.first = client, firm, first
        self.who: dict[str, dict[str, str]] = {}
        self.ids: dict[str, str] = {}
        self.projects = {p["code"]: p for p in self.story("projects", "code")}
        self.items = {i["code"]: i for i in self.story("items")}
        self.boq = {c: i for c, i in self.items.items() if not i.get("nonBoq")}
        self.materials = {c: i for c, i in self.boq.items() if not i.get("svc")}
        self.services = {c: i for c, i in self.boq.items() if i.get("svc")}
        self.requisitions = {r["no"]: r for r in self.story("reqs")}
        self.key_of = {p.name: p.key for p in firm.people}
        users = {p.user_id: p.key for p in firm.people}
        self.keepers = {
            s["name"]: KEEPERS.get(s["name"])
            or (users[s["manager"]], users.get(s["in_charge"] or "", ""))
            for s in self.story("stores")
        }

    def story(self, name: str, by: str = "project") -> list[dict[str, Any]]:
        """The records of this company's projects."""
        return [row for row in STORY[name] if row[by] in self.firm.projects]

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


def alter(table: str, row: str, **columns: Any) -> None:
    """Write some columns of one record: a number of days stands for that moment."""
    values = {
        c: dt.datetime.now(dt.UTC) + dt.timedelta(days=v) if isinstance(v, int | float) else v
        for c, v in columns.items()
    }
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                f"UPDATE {table} SET {', '.join(f'{c} = :{c}' for c in values)}"  # noqa: S608
                " WHERE id = :row"
            ),
            {**values, "row": row},
        )


@contextmanager
def numbered(function: str, written: str) -> Iterator[None]:
    """The next record gets the prototype's number; afterwards numbering carries on from it."""
    with owner_engine().begin() as conn:
        found = "SELECT pg_get_functiondef(CAST(:f AS regproc))"
        usual = str(conn.scalar(text(found), {"f": function}))
        fixed = re.sub(
            r"\$function\$.*\$function\$",
            f"$function$ BEGIN RETURN '{number(written)}'; END $function$",
            usual,
            flags=re.S,
        )
        conn.execute(text(fixed))
    try:
        yield
    finally:
        with owner_engine().begin() as conn:
            conn.execute(text(usual))


# -- the company, its people and its vendors --------------------------------------------------


def being_filled(name: str) -> str:
    """What the company is called until its filling is complete."""
    return f"{name} (being filled)"


def company(f: Filler) -> uuid.UUID:
    """A buyer with every module it uses switched on, and its people."""
    from app.cli import bootstrap_platform
    from app.core.registry_state import get_registry
    from app.platform.identity.public import VerifiedContact, create_user

    name, model, _, staff, without = f.firm
    platform, org = bootstrap_platform("GoXL"), uuid.uuid4()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisations (id, kind, name, status)"
                " VALUES (:i, 'buyer', :n, 'active')"
            ),
            {"i": org, "n": being_filled(name)},
        )
        number, pan = gstin(name, "Gujarat")
        conn.execute(
            text(
                "INSERT INTO organisation_profiles (org_id, org_kind, legal_name, gstin, pan,"
                " gstin_status, pan_status) VALUES (:o, 'buyer', :n, :g, :p, 'valid', 'valid')"
            ),
            {"o": org, "n": name, "g": number, "p": pan},
        )
        conn.execute(
            text("INSERT INTO organisation_settings (org_id, business_model) VALUES (:o, :m)"),
            {"o": org, "m": model},
        )
        for capability in set(get_registry().capabilities) - set(without.split()):
            conn.execute(
                text(
                    "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                    " VALUES (:o, :c, 'demo') ON CONFLICT DO NOTHING"
                ),
                {"o": org, "c": capability},
            )
    people = [(org, OrgKind.BUYER, p.key, p.name, email(p), p.role) for p in staff]
    for of, kind, key, full_name, address, role in people:
        with tenant_session(org_id=of, org_kind=kind) as db:
            f.ids[key] = str(
                create_user(
                    db,
                    org_id=of,
                    full_name=full_name,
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
            "address": "Meridian House, Alkapuri, 390007",
            "city": "Vadodara",
            "state": "Gujarat",
            "employees": 420,
            "purchase_team_size": 9,
            "sites": 2,
            "contact_name": "Rajiv Malhotra",
            "contact_email": email(next(p for p in staff if p.key == "admin")),
        },
    )
    f.call(
        "admin",
        "PATCH",
        "organisation/rules",
        json={
            "company_size": "medium",
            "business_model": model,
            "min_quotations": 2,
            "plan_due_soon_days": 14,
        },
    )
    for p in staff:
        if p.role in RIGHTS or p.role in ONLY:
            grant = (ONLY.get(p.role) or SEES + RIGHTS[p.role]).split()
            f.put("admin", f"access/users/{f.ids[p.key]}/overrides", grant=grant)
    return org


def projects(f: Filler) -> None:
    # The newest project is listed first, and the one with a history belongs there.
    for code, p in reversed(f.projects.items()):
        draft = f.post(
            "admin",
            "capex/drafts",
            code=code,
            name=p["name"],
            business_model={"epc": "epc", "general_contractor": "other"}.get(
                f.firm.model, "manufacturing_capex"
            ),
            client=p["client"],
            contract_value_paise=paise(p["value"]),
            duration_months=p["months"],
            start_date=day(p["start"]),
            state=p["state"],
            location=p["location"],
            target_saving_bp=round((1 - p["capex"] / p["tender"]) * 10_000),
        )["id"]
        left = p["tender"]
        for item in (i for i in f.boq.values() if i["project"] == code):
            if p.get("sample") and item.get("svc"):
                continue  # in those two documents the services come on top of the tender value
            left -= item["tender"] * item["approved"]
            f.post(
                "admin",
                f"capex/drafts/{draft}/lines",
                description=item["desc"],
                uom=UNIT.get(item["uom"], item["uom"]),
                tender_rate_paise=paise(item["tender"]),
                quantity=str(item["approved"]),
                line_type="service" if item.get("svc") else "material",
                item_code=item["code"],
                department=item["dept"],
            )
        if left >= 1:
            f.post(
                "admin",
                f"capex/drafts/{draft}/lines",
                description="Balance of tender scope, not yet broken into items",
                uom="Lot",
                tender_rate_paise=paise(left),
                quantity="1",
                line_type="service",
                department="Not split into items yet",
            )
        f.put(
            "admin",
            f"capex/drafts/{draft}/departments",
            departments=[
                {
                    "name": d["name"],
                    "capex_share_bp": d["share"] * 100,
                    "head_user_id": f.ids[f.key_of[d["head"]]],
                }
                for d in [
                    *(d for d in STORY["departments"] if d["project"] == code),
                    {"name": "Stores", "head": "Vivek Pandya", "share": 0},
                ]
            ],
        )
        made = f.ids[code] = f.post("admin", f"capex/drafts/{draft}/create")["project_id"]
        deliver()
        exact_budget(made, paise(p["capex"]))
        tender.fill(f, code)
        for person in f.firm.people:
            if person.role not in ("super_admin", "ceo") and code in person.projects:
                f.post(
                    "admin",
                    f"projects/{made}/team",
                    user_id=f.ids[person.key],
                    project_role=person.role,
                )
        for d in f.call("admin", "GET", f"projects/{made}/departments"):
            f.ids[f"{code} {d['name']}"] = d["id"]
        if p["base"]["poCount"]:
            opening(f, code)
    for s in f.story("stores"):
        f.ids[s["name"]] = f.post(
            "admin",
            "inventory/stores",
            project_id=f.ids[s["project"]],
            name=s["name"],
            kind=s["kind"],
            manager_user_id=f.ids[f.keepers[s["name"]][0]],
            in_charge_user_id=f.ids.get(f.keepers[s["name"]][1]),
        )["id"]
    f.put(
        "admin",
        "approvals/rules/requisition",
        bands=[{"up_to_paise": None, "steps": ["project_manager"]}],
    )
    f.put(
        "admin",
        "approvals/rules/order",
        bands=[
            {"up_to_paise": paise(5_00_000), "steps": CHAIN[:2]},
            {"up_to_paise": paise(1_00_00_000), "steps": CHAIN},
            {"up_to_paise": None, "steps": [*CHAIN, "super_admin"]},
        ],
    )


def exact_budget(project: str, budget: int) -> None:
    """The prototype's budget is a round sum; a saving in whole basis points misses it by a
    little, so the plan and its departments take the round sum."""
    with owner_engine().begin() as conn:
        plan = conn.scalar(
            text(
                "UPDATE capex_plans SET capex_budget_paise = :b,"
                " planned_saving_paise = tender_value_paise - :b WHERE project_id = :p"
                " RETURNING id"
            ),
            {"b": budget, "p": project},
        )
        conn.execute(
            text(
                "UPDATE capex_allocations SET amount_paise = round(CAST(:b AS bigint)"
                " * share_bp / 10000.0)"
                " WHERE plan_id = :p"
            ),
            {"b": budget, "p": plan},
        )


def opening(f: Filler, code: str) -> None:
    """What the project had bought before the company used this system."""
    base, first = f.projects[code]["base"], TODAY.replace(day=1)
    monthly = [paise(v) for v in base["monthly"]]
    months = [first]
    while len(months) < len(base["monthly"]):
        months.append((months[-1] - dt.timedelta(days=1)).replace(day=1))
    months.reverse()
    # The prototype adds the orders of this system to the last month, whatever their date.
    for p in STORY["pos"]:
        placed = (TODAY + dt.timedelta(days=p["issued"])).replace(day=1)
        if p["project"] == code and placed in months:
            value = paise(p["rate"] * p["qty"])
            monthly[months.index(placed)] -= value
            monthly[-1] += value
    f.put(
        "admin",
        f"capex/projects/{f.ids[code]}/opening",
        orders=base["poCount"],
        committed_paise=paise(base["committed"]),
        received_paise=paise(base["actual"]),
        saving_paise=paise(base["savings"]),
        by_month=[
            {"month": f"{m:%Y-%m}", "committed_paise": v}
            for m, v in zip(months, monthly, strict=True)
        ],
    )


def masters(f: Filler) -> None:
    groups: dict[str, str] = {}

    def group(where: str, name: str) -> str:
        if (where + name) not in groups:
            short = "".join(w[0] for w in re.findall(r"\w+", name)) + str(len(groups) + 1)
            groups[where + name] = f.post(
                "admin", f"{where}/categories", code=short.upper(), name=name
            )["id"]
        return groups[where + name]

    for code, i in f.materials.items():
        made = f.ids[code] = f.post(
            "admin",
            "materials/items",
            item_code=code,
            description=i["desc"],
            uom=i["uom"],
            category_id=group("materials", i["cat"]),
            hsn_code=i["hsn"],
        )["id"]
        if code in INDEX and f.ids.get("prices"):
            f.put(
                "admin",
                f"market-rates/links/{made}",
                commodity_code=INDEX[code],
                base_month=LINKED_FROM,
            )
    for code, i in f.services.items():
        f.ids[code] = f.post(
            "admin",
            "services/items",
            service_code=code,
            title=i["desc"],
            unit=UNIT.get(i["uom"], i["uom"]),
            sac_code=i["hsn"],
            category_id=group("services", i["sub"]),
        )["id"]


def rates(f: Filler) -> None:
    """The rates the buyer set by hand, over those the tender's quantities brought."""
    for code, i in f.boq.items():
        kind = "services" if i.get("svc") else "materials"
        market = i.get("std") or round(i["capex"] * 0.98, 2)
        line = f.put(
            "admin",
            f"{kind}/projects/{f.ids[i['project']]}/items/{f.ids[code]}",
            tender_rate_paise=paise(i["tender"]),
            capex_rate_paise=paise(i["capex"]),
            approved_qty=str(i["approved"]),
            **({} if i.get("svc") else {"benchmark_rate_paise": paise(market)}),
        )
        f.ids[f"line {code}"] = line["id"]


def openings(f: Filler) -> None:
    """What each project had bought before this system, 3% under the approved rate. Entered
    after the buying: as in the prototype, one request asks for more than is then left."""
    for i in f.items.values():
        if i.get("before"):
            f.put(
                "admin",
                f"materials/projects/{f.ids[i['project']]}/items/{f.ids[i['code']]}/opening",
                ordered_qty=str(i["before"]),
                value_paise=round(paise(i["capex"]) * i["before"] * 0.97),
            )


def vendor(f: Filler, s: Seller) -> None:
    """Registers itself, unless it has for the company before; is invited, checked by one
    person and approved by another."""
    if f.first:
        f.who[s.key] = f.first.who[s.key]
        for paper in ("", " gst_certificate", " pan_card", " account", " cheque"):
            f.ids[s.key + paper] = f.first.ids[s.key + paper]
        accept(f, s)
        return
    asked = f.post("", "auth/otp/request", channel="email", destination=seller_email(s))
    sent = f.client.app.state.messaging.email.sent[-1].body
    code = re.search(r"\b(\d{6})\b", sent)
    assert code, sent
    ticket = f.post("", "auth/otp/verify", challenge_id=asked["challenge_id"], code=code.group(1))
    tax_no, pan = gstin(s.company, s.state)
    goods = s.kind == "material_supplier"
    made = f.post(
        "",
        "vendors/register",
        signup_ticket=ticket["signup_ticket"],
        full_name=s.contact,
        password=PASSWORD,
        vendor={
            "legal_name": s.company,
            "gstin": tax_no,
            "pan": pan,
            "vendor_kind": s.kind,
            "vendor_type": s.trade,
            ("product" if goods else "service") + "_categories": list(s.categories),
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
    f.ids[f"{s.key} account"] = f.post(
        s.key,
        "vendors/me/bank-accounts",
        account_holder=s.company,
        bank_name="State Bank of India",
        branch=s.city,
        ifsc="SBIN0001234",
        account_type="current",
        account_number=str(10**11 + len(f.ids)),
    )["id"]
    f.ids[f"{s.key} cheque"] = f.call(
        s.key,
        "POST",
        "vendors/me/documents",
        data={"doc_type": "cancelled_cheque", "bank_account_id": f.ids[f"{s.key} account"]},
        files={"file": ("cheque.pdf", PDF + uuid.uuid4().bytes, "application/pdf")},
    )["id"]
    accept(f, s)


def accept(f: Filler, s: Seller) -> None:
    rel = f.ids[f"rel {s.key}"] = f.post(
        "admin",
        "vendors/relationships",
        gstin=gstin(s.company, s.state)[0],
        categories=list(s.categories),
    )["id"]
    here = f"vendors/relationships/{rel}"
    f.post(s.key, f"vendors/me/relationships/{rel}/accept")
    for kind in ("gst_certificate", "pan_card"):
        f.post("manager", f"{here}/documents/{f.ids[f'{s.key} {kind}']}/accept")
    f.post("manager", f"{here}/check/mark_checked")
    f.post("admin", f"{here}/approve")
    f.post("admin", f"{here}/documents/{f.ids[f'{s.key} cheque']}/accept")
    f.post("admin", f"{here}/bank-accounts/{f.ids[f'{s.key} account']}/verify")


# -- buying -----------------------------------------------------------------------------------


def approve(f: Filler, request: str, code: str, steps: int = 9, *, done: float = 0) -> None:
    """Whoever each step waits for, until it is through or `steps` have signed. The last
    signature is given `done` days from today, the others one after another before it."""
    signed = 0
    while signed < steps:
        now = f.call("admin", "GET", f"approvals/{request}")
        if now["status"] != "pending":
            break
        step = next(s for s in now["steps"] if s["status"] == "pending")
        who = TURN.get(step["role"]) or ON[code][step["role"]]
        f.post(who, f"approvals/{request}/approve", comment="Checked and approved")
        signed += 1
    deliver()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE approval_steps SET acted_at = now() + make_interval(secs =>"
                " (:d - 0.4 * (:n - step_no)) * 86400) WHERE request_id = :r"
                " AND acted_at IS NOT NULL"
            ),
            {"d": done, "n": signed, "r": request},
        )
        conn.execute(
            text(
                "UPDATE approval_requests SET decided_at = now() + make_interval(secs =>"
                " :d * 86400) WHERE id = :r AND decided_at IS NOT NULL"
            ),
            {"d": done, "r": request},
        )


def raised(f: Filler, no: str) -> float:
    """When it was asked for. Of two asked for on one day, the later in the list is newer."""
    if no in RAISED:
        return RAISED[no]
    place, asked = list(f.requisitions).index(no) / 1000, f.requisitions[no]
    return float(asked["createdAt"]) - 0.1 + place


def requisition(f: Filler, r: dict[str, Any], decided: float) -> str:
    item, code = f.items[r["item"]], r["project"]
    kind = "material" if r["item"] in f.materials else "small_store"
    extra: dict[str, Any] = {"item_id": f.ids[r["item"]]} if kind == "material" else {}
    if kind != "material":
        extra = {"description": item["desc"], "uom": UNIT.get(item["uom"], item["uom"])}
    if item["cat"] == "Services":
        kind, extra["sac_code"] = "service", item["hsn"]
    if f"{code} {r['dept']}" in f.ids:
        extra["department_id"] = f.ids[f"{code} {r['dept']}"]
    if r["location"] in f.keepers:
        extra["store_id"] = f.ids[r["location"]]
    who = f.key_of[r["by"]]
    with numbered("requisitions_next_number", r["no"]):
        made = f.post(
            who,
            "requisitions",
            project_id=f.ids[code],
            kind=kind,
            quantity=str(r["qty"]),
            required_by=day(max(r["requiredBy"], 1)),
            priority=r["priority"].lower(),
            estimated_rate_paise=paise(item["capex"]),
            location=r["location"],
            remarks=r.get("remarks"),
            **extra,
        )["id"]
    f.ids[r["no"]] = str(made)
    f.post(who, f"requisitions/{made}/submit")
    asked = f.call("admin", "GET", f"requisitions/{made}")["approval_request_id"]
    alter("requisitions", made, created_at=raised(f, r["no"]), required_by=r["requiredBy"])
    alter("approval_requests", asked, created_at=raised(f, r["no"]))
    if r["status"] != "Awaiting Approval":
        approve(f, asked, code, done=decided)
        alter("requisitions", made, decided_at=decided)
    return str(made)


def calendar(f: Filler) -> dict[str, dict[str, float]]:
    """When each RFQ passed each stage. The order dates are the prototype's; the days before
    them are shared out so that every stage takes, on average, what the prototype shows."""
    orders = {p["rfqId"]: p["issued"] for p in STORY["pos"] if "rfqId" in p}
    plans: dict[str, dict[str, float]] = {}
    for r in f.story("rfqs"):
        at = plans[r["id"]] = {"raised": raised(f, r["reqNo"])}
        if r["id"] in orders:
            at["ordered"] = float(orders[r["id"]]) - 0.1
            at["awarded"] = at["ordered"] - ORDERING
            at["quoted"] = at["awarded"] - COMPARING
        elif r["id"].endswith("0115"):
            at |= {"awarded": -2.6, "agreed": -8.0, "talks": -8.0 - TALKING}
            at["quoted"] = at["talks"] - COMPARING
        elif r["id"].endswith("0113"):
            at |= {"talks": -6.0, "quoted": -6.0 - COMPARING}
        else:
            at["quoted"] = -0.3 if r["issuedAt"] > -5 else -0.8
    usual = sum(STAGE_DAYS.values())
    room = {k: at["quoted"] - at["raised"] for k, at in plans.items()}
    left, taken = usual * len(room), {}
    for n, (key, days) in enumerate(sorted(room.items(), key=lambda x: x[1])):
        taken[key] = min(days, left / (len(room) - n))
        left -= taken[key]
    for key, at in plans.items():
        share = taken[key] / usual
        at["released"] = at["quoted"] - STAGE_DAYS["quotes"] * share
        at["made"] = at["released"] - STAGE_DAYS["sending"] * share
        at["decided"] = at["made"] - STAGE_DAYS["vendors"] * share
        at["raised"] = at["decided"] - STAGE_DAYS["approval"] * share
    return plans


def buy(f: Filler, r: dict[str, Any], at: dict[str, float]) -> None:
    """One purchase through an RFQ, as far as the prototype's has gone."""
    asked, code = f.requisitions[r["reqNo"]], r["project"]
    req = requisition(f, asked, at["decided"])
    alter("requisitions", req, created_at=at["raised"])
    invited = [v.lower() for v in r["invited"]]
    # The prototype asked one maker for two of these; an RFQ here goes to two or more.
    spare = [] if len(invited) > 1 else ["v002" if invited[0] != "v002" else "v001"]
    with numbered("rfq_next_number", r["id"]):
        rfq = f.post(
            "officer",
            "rfq",
            requisition_id=req,
            quotation_deadline=day(10),
            vendor_org_ids=[f.ids[v] for v in invited + spare],
        )["id"]
    f.ids[r["id"]] = str(rfq)
    f.post("officer", f"rfq/{rfq}/release")
    alter(
        "rfqs", rfq,
        created_at=at["made"], released_at=at["released"], required_by=asked["requiredBy"],
    )  # fmt: skip
    if spare:
        with owner_engine().begin() as conn:
            conn.execute(
                text("DELETE FROM rfq_vendors WHERE rfq_id = :r AND vendor_org_id = :v"),
                {"r": rfq, "v": f.ids[spare[0]]},
            )
    gst = GST.get(f.items[asked["item"]]["cat"], 1800)
    po = next((p for p in STORY["pos"] if p.get("rfqId") == r["id"]), None)
    quotes = r["quotes"]
    if not quotes and po:  # the prototype keeps only the order; its rate was the quote
        quotes = {
            po["vendor"]: {
                "rate": po["rate"],
                "freight": po["freight"],
                "days": po["delivery"] - po["issued"],
                "credit": int(po["payTerms"].split()[0]),
            }
        }
    for n, (v, q) in enumerate(quotes.items()):
        made = f.post(
            v.lower(),
            f"quotations/rfqs/{rfq}/quote",
            basic_rate_paise=paise(q["rate"]),
            gst_bp=po["gstPct"] * 100 if po else gst,
            delivery_days=q["days"],
            validity_days=q.get("validity", 30),
            credit_days=q.get("credit", 0),
            advance_bp=q.get("advance", 0) * 100,
            technical_compliance=MARKS[q.get("compliance", "Full")],
            freight_paise=paise(q.get("freight", 0)),
            other_charges_paise=paise(q.get("other", 0)),
            make_brand=q.get("make"),
            remarks=q.get("techNote"),
        )
        earlier = 0.12 * n * (at["quoted"] - at["released"])
        alter("quotations", made["id"], submitted_at=at["quoted"] - earlier)
    if "talks" in at:
        negotiate(f, rfq, r["id"], at)
    if "awarded" in at:
        award(f, rfq, code, po, at)
    alter("rfqs", rfq, quotation_deadline=r["deadline"])


def award(f: Filler, rfq: str, code: str, po: dict[str, Any] | None, at: dict[str, float]) -> None:
    quotes = f.call("officer", "GET", f"quotations/rfqs/{rfq}/comparison")["quotes"]
    best = f.ids["v014"] if po is None else f.ids[po["vendor"].lower()]
    chosen = next(q for q in quotes if q["vendor_org_id"] == best)
    alone = {"below_min_quotes_reason": "Rate confirmed against the last order"}
    given = f.post(
        "officer",
        f"quotations/rfqs/{rfq}/award",
        quotation_id=chosen["id"],
        **({} if chosen["rank"] == 1 else {"reason": "Best delivery and quality record"}),
        **(alone if len(quotes) < 2 else {}),
        **({"exception_reason": "Agreed with the client"} if chosen["exceptions"] else {}),
    )
    alter("quotation_awards", given["id"], decided_at=at["awarded"])
    alter("approval_requests", given["approval_id"], created_at=at["awarded"])
    if po is None:  # it waits at Accounts
        approve(f, given["approval_id"], code, 2, done=-2.1)
        return
    with numbered("po_next_number", po["no"]):
        approve(f, given["approval_id"], code, done=at["ordered"])
    orders = f.call("admin", "GET", "purchase-orders")
    deliveries(f, next(p for p in orders if p["award_id"] == given["id"]), po, code)


def deliveries(f: Filler, made: dict[str, Any], po: dict[str, Any], code: str) -> None:
    """What the vendor and the store did with an order."""
    seller, no = po["vendor"].lower(), made["id"]
    if "ackAt" in po:
        f.post(seller, f"purchase-orders/vendor/{no}/acknowledge")
    if "grns" in po:
        sent = po.get("dispatch") or {"date": po["grns"][0]["date"] - 2, "lr": "LR-70316"}
        f.post(
            seller,
            f"purchase-orders/vendor/{no}/dispatch",
            dispatched_on=day(sent["date"]),
            reference=sent["lr"],
        )
        for g in po["grns"]:
            receive(f, no, g, sent.get("vehicle", "GJ-06-AT-3107"), code)
        for bill in po["invoices"]:
            invoice(f, no, seller, bill, code)
    if po["status"] == "Closed":
        f.post(ON[code]["project_manager"], f"purchase-orders/{no}/close")
        alter("purchase_orders", no, closed_at=po["invoices"][0]["paidAt"])
    alter("purchase_orders", no, issued_at=po["issued"] - 0.1, delivery_due=po["delivery"])
    if "ackAt" in po:
        alter("purchase_orders", no, acknowledged_at=po["ackAt"])


def receive(f: Filler, no: str, g: dict[str, Any], vehicle: str, code: str) -> None:
    store = "Dahej Site Store 1" if code == EPC else "Halol Plant Store"
    challan = f.call(
        ON[code]["store"],
        "POST",
        f"receiving/orders/{no}/challans",
        data={
            "challan_no": f"CH-{g['no'][-4:]}",
            "challan_date": day(g["date"]),
            "qty": str(g["qty"]),
            "store_id": f.ids[store],
            "vehicle_no": vehicle.replace("-", ""),
        },
        files={"file": ("challan.pdf", PDF, "application/pdf")},
    )
    grn = f.post(
        ON[code]["store"],
        f"receiving/challans/{challan['id']}/grn",
        qty_received=str(g["qty"]),
        received_on=day(g["date"]),
    )
    f.post(
        ON[code]["project_manager"],
        f"receiving/grns/{grn['id']}/confirm",
        remarks=g.get("remarks", "Counted and checked"),
    )
    deliver()


def invoice(f: Filler, no: str, seller: str, bill: dict[str, Any], code: str) -> None:
    made = f.post(
        seller,
        f"invoices/me/orders/{no}",
        invoice_no=bill["no"],
        invoice_date=day(bill["date"]),
        lines=[{"line_ref": 1, "qty": str(bill["qty"]), "rate_paise": paise(bill["rate"])}],
        freight_paise=paise(bill["freight"]),
    )["id"]
    alter("purchase_invoices", made, submitted_at=bill["date"])
    if bill["status"] == "Submitted":
        return
    checked = f.post("accounts", f"invoices/{made}/verify")
    if checked["status"] != "verified":
        raise SystemExit(f"{bill['no']} did not match: {checked['match_issues']}")
    if checked.get("payment_request_id"):
        approve(f, checked["payment_request_id"], code, done=bill["date"] + 2)
    if bill["status"] == "Paid":
        f.post(
            "accounts",
            f"invoices/{made}/pay",
            paid_on=day(bill["paidAt"]),
            mode="rtgs",
            utr=f"SBINR5{TODAY.year}{bill['no'][-4:]}",
        )


STORY_TALKS: dict[str, dict[str, Any]] = {
    "RFQ-2026-0113": {
        "firms": ("v006", "v008", "v019"),
        "rounds": [
            ("sealed", {"v006": 1130, "v008": 1150, "v019": 1128}, "Target Rs 1,120 per metre")
        ],
    },
    "RFQ-2026-0115": {
        "firms": ("v014", "v010", "v022"),
        "rounds": [
            ("sealed", {"v014": 34950, "v010": 35800, "v022": 35500}, None),
            ("auction", {"v022": 35200, "v014": 34800}, None),
        ],
        "final": "v014",
    },
}


def negotiate(f: Filler, rfq: str, story: str, at: dict[str, float]) -> None:
    """Its rounds, with the prototype's bids."""
    n = STORY_TALKS[story]
    firms = {v: f.ids[v] for v in n["firms"]}
    talk = f.post("officer", "negotiations", rfq_id=rfq, vendor_org_ids=list(firms.values()))["id"]
    f.post("engineer", f"negotiations/{talk}/approve-technical")
    f.post("manager", f"negotiations/{talk}/approve-commercial")
    for kind, bids, note in n["rounds"]:
        f.post(
            "manager",
            f"negotiations/{talk}/rounds",
            kind=kind,
            deadline_hours=72,
            vendor_org_ids=[firms[v] for v in bids],
            target_note=note,
        )
        for v, rate in bids.items():
            mine = f.call(v, "GET", "negotiations/me/requests")["requests"]
            turn = next(m["round_id"] for m in mine if m["open"])
            f.post(v, f"negotiations/me/rounds/{turn}/bid", basic_rate_paise=paise(rate))
        f.post("manager", f"negotiations/{talk}/rounds/close")
    alter("negotiations", talk, proposed_at=at["talks"])
    if "final" in n:
        f.post(
            "manager",
            f"negotiations/{talk}/finalise",
            vendor_org_id=firms[n["final"]],
            remarks="Rate reduced 1.14%; delivery in 45 days kept",
        )
        alter("negotiations", talk, finalised_at=at["agreed"])


def buying(f: Filler) -> None:
    bulk = bulk_orders(f)
    dates = calendar(f)
    rfqs = {r["reqNo"]: r for r in f.story("rfqs")}
    called = {p["reqNo"]: p for p in f.story("pos") if "bulkNo" in p}
    for no, r in f.requisitions.items():
        if no in rfqs:
            buy(f, rfqs[no], dates[rfqs[no]["id"]])
        elif no in called:
            call_off(f, r, called[no], bulk[called[no]["bulkNo"]])
        else:
            requisition(f, r, min(raised(f, no) + 1, -0.1))
        print("Requisition", no, r["status"])


def bulk_orders(f: Filler) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for b in STORY["bulk"]:
        sites = [a for a in b["allocations"] if a["project"] in f.projects]
        if not sites:
            continue
        others = sum(a["qty"] for a in b["allocations"] if a not in sites)
        made = f.post(
            "manager",
            "bulk-orders",
            item_id=f.ids[sites[0]["item"]],
            vendor_org_id=f.ids[b["vendor"].lower()],
            reference_project_id=f.ids[sites[0]["project"]],
            quantity=str(b["qty"] - others if sites[0]["item"] == b["item"] else sites[0]["qty"]),
            rate_paise=paise(b["rate"]),
            gst_bp=b["gstPct"] * 100,
            freight_per_unit_paise=paise(b["freightPerUnit"]),
            credit_days=45,
            valid_till=day(b["validTill"]),
            call_off_notice_days=b["callOffLeadDays"],
            min_call_off_qty=str(b["minCallOff"]),
            terms=b["terms"],
            allocations=[
                {
                    "project_id": f.ids[a["project"]],
                    "store_id": f.ids[a["siteName"]],
                    "quantity": str(a["qty"]),
                }
                for a in sites
            ],
        )
        if made.get("approval_request_id"):
            approve(f, made["approval_request_id"], sites[0]["project"], done=-7)
        alter("bulk_orders", made["id"], created_at=b["createdAt"])
        out[b["no"]] = f.call("admin", "GET", f"bulk-orders/{made['id']}")
    return out


def call_off(f: Filler, r: dict[str, Any], po: dict[str, Any], bulk: dict[str, Any]) -> None:
    req = requisition(f, r, po["issued"] - 0.05)
    site = next(a for a in bulk["allocations"] if a["store_id"] == f.ids[po["siteName"]])
    with numbered("po_next_number", po["no"]):
        called = f.post(
            "manager",
            f"bulk-orders/{bulk['id']}/call-offs",
            allocation_id=site["id"],
            quantity=str(po["qty"]),
            required_by=day(po["delivery"]),
            requisition_id=req,
        )
        deliver()
    alter("bulk_call_offs", called["call_off"]["id"], released_at=po["issued"])
    orders = f.call("admin", "GET", "purchase-orders")
    deliveries(f, next(p for p in orders if p["number"] == number(po["no"])), po, r["project"])


# -- the other modules ------------------------------------------------------------------------


def services(f: Filler) -> None:
    f.put("admin", "service-orders/standards", tds_section="194C_company", retention_bp=500)
    for s in f.story("service_orders"):
        code, seller = s["project"], s["vendor"].lower()
        item = next(
            c for c, i in f.services.items() if i["project"] == code and i["desc"] == s["title"]
        )
        o = f.post(
            "officer",
            "service-orders",
            vendor_org_id=f.ids[seller],
            title=s["title"],
            site=s["site"],
            project_id=f.ids[code],
            gst_bp=1800,
            retention_bp=s.get("retPct", 0) * 100,
            pay_days=s["payDays"],
            start_date=day(s["start"]),
            end_date=day(s["end"]),
            scope=s["scope"],
            lines=[{"item_id": f.ids[item], "qty": str(s["qty"]), "rate_paise": paise(s["rate"])}],
        )
        for e in s["equipment"]:
            f.post(
                "officer",
                f"service-orders/{o['id']}/equipment",
                name=e["name"],
                spec=e["spec"],
                owner=e["own"].lower(),
                qty=e["qty"],
                registration=e.get("reg"),
                rate_paise=paise(e["rate"]),
                rate_unit=e["unit"],
                from_date=day(e["from"]),
                to_date=day(e["to"]),
            )
        sent = f.post("officer", f"service-orders/{o['id']}/submit")
        if sent["status"] == "pending_approval":
            approve(f, sent["approval_request_id"], code, done=s["created"] + 1)
        o = f.post("officer", f"service-orders/{o['id']}/release")
        alter("service_orders", o["id"], created_at=s["created"], released_at=s["releasedAt"])
        if "ackAt" in s:
            f.post(seller, f"service-orders/me/orders/{o['id']}/acknowledge")
            alter("service_orders", o["id"], acknowledged_at=s["ackAt"])
        for bill in s.get("bills", ()):
            running_bill(f, o, bill, seller, code)
        if s["status"] == "Completed":
            f.post("officer", f"service-orders/{o['id']}/complete")
        print("Service order", s["no"], s["title"])


def running_bill(
    f: Filler, o: dict[str, Any], bill: dict[str, Any], seller: str, code: str
) -> None:
    made = f.post(
        seller,
        f"service-orders/me/orders/{o['id']}/ra-bills",
        bill_date=day(bill["date"]),
        quantities={o["lines"][0]["id"]: str(bill["qty"])},
        note=bill["note"],
    )
    here, on = f"service-orders/ra-bills/{made['id']}", bill["date"]
    f.post(ON[code]["site"], f"{here}/certify", note=bill["note"])
    alter("ra_bills", made["id"], created_at=on, certified_at=on)
    if bill["status"] != "Paid":
        return
    f.post(ON[code]["project_manager"], f"{here}/approve")
    f.post(
        seller,
        f"service-orders/me/orders/{o['id']}/ra-bills/{made['id']}/invoice",
        invoice_no=bill["no"].replace("RA-", "TI-"),
        invoice_date=day(on),
        taxable_paise=made["taxable_paise"],
        gst_paise=made["gst_paise"],
    )
    checked = f.post("accounts", f"{here}/verify", note="Checked with the measurement sheet")
    if checked.get("finance_request_id"):
        approve(f, checked["finance_request_id"], code, done=on + 3)
    f.post(
        "accounts",
        f"{here}/pay",
        paid_on=day(min(bill["paidAt"], 0)),
        mode="neft",
        utr=f"SBINN5{TODAY.year}{bill['no'].replace('-', '')}",
    )
    alter("ra_bills", made["id"], approved_at=on + 1, paid_at=min(bill["paidAt"], 0))


def stock(f: Filler) -> None:
    for s in (s for s in STORY["stock"] if s["site"] in f.keepers):
        keeper, store = f.keepers[s["site"]][0], f.ids[s["site"]]
        held = f.call(keeper, "GET", f"inventory/stock?store_id={store}")
        there = next((h for h in held if h["item_code"] == s["item"]), None)
        if there:  # a delivery opened this card; the count brings it to the shelf's figure
            f.post(
                keeper,
                f"inventory/stock/{there['id']}/count",
                counted_qty=str(s.get("qty", 0)),
                min_qty=str(s["min"]),
                reason="Monthly stock count",
            )
            continue
        known = {"material_item_id": f.ids[s["item"]]} if s["item"] in f.materials else {}
        f.post(
            keeper,
            "inventory/stock",
            store_id=store,
            rate_paise=paise(s["rate"]),
            min_qty=str(s["min"]),
            opening_qty=str(s.get("qty", 0)),
            **(
                known
                or {
                    "item_code": s["item"],
                    "description": s["desc"],
                    "uom": s["uom"],
                    "hsn_code": s["hsn"],
                }
            ),
        )
    states = {"In use": "in_use", "Idle": "idle", "Under repair": "under_repair"}
    for a in f.story("assets"):
        made = f.post(
            "admin",
            "inventory/assets",
            name=a["name"],
            asset_class=a["cls"],
            project_id=f.ids[a["project"]],
            store_id=f.ids[a["site"]],
            purchase_date=day(a["date"]),
            cost_paise=paise(a["cost"]),
            custodian=a.get("custody", "Site team"),
            vendor_name=a["vendor"],
        )
        if a["status"] == "Disposed":
            f.post(
                "admin",
                f"inventory/assets/{made['id']}/dispose",
                disposed_on=day(-60),
                sale_value_paise=paise(a["cost"] * 0.35),
            )
        else:
            f.post("admin", f"inventory/assets/{made['id']}/status", status=states[a["status"]])
    for lot in f.story("reusable"):
        made = f.post(
            "admin",
            "inventory/reusable",
            name=lot["name"],
            project_id=f.ids[lot["project"]],
            store_id=f.ids[lot["site"]],
            qty=str(lot["qty"]),
            uom=lot["uom"],
            unit_cost_paise=paise(lot["unit"]),
            max_uses=lot["maxUses"],
            vendor_name=lot["vendor"],
        )
        f.post("admin", f"inventory/reusable/{made['id']}/cycle", cycles=lot["uses"])


# The materials whose team the prototype has already told that it is time to buy.
TOLD = {
    "P-E101", "TS-E101", "FL-E101", "TC-E101",
    "C-M101", "RS-M101", "MD-M101", "TS-M101", "V-M101", "PF-M101", "AC-M101", "TC-M101",
    "C-G101", "RS-G101", "V-G101", "PF-G101", "AC-G101", "MD-G101", "TC-G101",
}  # fmt: skip


def planning(f: Filler) -> None:
    """The prototype's plan. Its time to buy counts 21 days to compare and order as well."""
    for code, p in f.projects.items():
        for row in p["plan"]:
            made = f.post(
                "officer",
                f"planner/projects/{f.ids[code]}/items",
                project_line_id=f.ids[f"line {row['code']}"],
                quantity=str(row["qty"]),
                needed_on_site=day(row["needBy"]),
                lead_time_days=row["needBy"] - row["rfqBy"],
                department_id=f.ids[f"{code} {f.items[row['code']]['dept']}"],
                note="The lead time includes 21 days to compare and order",
            )
            if row["code"] in TOLD:
                f.post("officer", f"planner/items/{made['id']}/notify")
        f.post(
            "admin",
            f"schedule/projects/{f.ids[code]}/draft",
            start_date=day(p["start"]),
            months=p["months"],
        )
    with owner_engine().begin() as conn:  # the team has read them
        conn.execute(
            text("UPDATE notifications SET read_at = now() WHERE source_module = 'planner'")
        )


def accounts(f: Filler) -> None:
    for b in f.story("bills"):
        f.post(
            "accounts",
            "payables/bills",
            vendor_org_id=f.ids[b["vendor"].lower()],
            invoice_no=b["no"],
            invoice_date=day(b["invoiceDate"]),
            due_date=day(b["dueDate"]),
            amount_paise=paise(b["amount"]),
            description=b["desc"],
            hsn_sac=b.get("hsn"),
            gst_rate_bp=1800,
            project_id=f.ids[b["project"]],
        )


CANCELLED = "V030"  # the prototype's vendor whose GST registration was cancelled


def registration_cancelled(f: Filler, org: uuid.UUID) -> None:
    """A check of the vendor's GSTIN that found it cancelled, after every company had approved
    the vendor; then the company's invoices are checked again. A demonstration has no real
    provider to ask, so the answer is written in as one would have given it."""
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO vendor_tax_checks (id, org_id, gstin, pan, provider, simulated,"
                " checksum_ok, state_code, pan_matches_gstin, gstin_status, registered_name,"
                " outcome, problems, note, requested_by_org)"
                " SELECT :id, org_id, gstin, pan, 'demonstration', false, true, left(gstin, 2),"
                " true, 'cancelled', display_name, 'problem', ARRAY['GSTIN is cancelled'],"
                " 'Invented for the demonstration', :by FROM vendor_profiles WHERE org_id = :v"
            ),
            {"id": uuid.uuid4(), "by": org, "v": f.ids[CANCELLED.lower()]},
        )
    f.post("accounts", "payables/gst/reconcile")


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
    if f.first:  # every company reads the same government prices
        f.ids["prices"] = f.first.ids["prices"]
        return
    from app.modules.market_rates.fetch import fetch_and_load

    platform = uuid.UUID(f.ids["platform"])
    with tenant_session(org_id=platform, org_kind=OrgKind.PLATFORM) as db:
        done = fetch_and_load(db, org_id=platform, get=government_file)
    if done["history"]["status"] != "loaded":
        raise RuntimeError(f"the older government prices did not load: {done['history']}")
    f.ids["prices"] = done["last_month"]
    print("Government prices up to", f.ids["prices"])


STATES = {
    "Chhattisgarh": "22", "Gujarat": "24", "Haryana": "06", "Jharkhand": "20", "Karnataka": "29",
    "Maharashtra": "27", "Odisha": "21", "Punjab": "03", "Rajasthan": "08", "Tamil Nadu": "33",
    "Telangana": "36", "West Bengal": "19",
}  # fmt: skip
WORKS = ("contractor", "service_provider")
BASE = uuid.uuid4()  # the same firms for every company
STANDING = {
    "Approved": "approved", "Pending Verification": "pending_check",
    "Blacklisted": "blacklisted", "Suspended": "suspended",
}  # fmt: skip


def vendor_base(f: Filler, org: uuid.UUID) -> None:
    """The rest of the prototype's vendor list: firms the company has known for years, which
    play no part in the story. More than two hundred, so they are written straight in."""
    from app.integrations.tax_identity import gstin_check_digit
    from app.modules.vendors.service import normalise_any_categories

    rows = []
    for v in json.loads(Path(__file__).with_name("vendor-base.json").read_text("utf-8")):
        _, pan = gstin(f"{v['id']} {v['name']}", v["state"])
        kind = {"Contractor": "contractor", "Service Provider": "service_provider"}.get(
            v["type"], "material_supplier"
        )
        cats = normalise_any_categories(v["cats"])
        first = f"{STATES[v['state']]}{pan}1Z"
        rows.append(
            {
                "v": uuid.uuid5(BASE, v["id"]), "r": uuid.uuid4(), "o": org, "by": f.ids["admin"],
                "name": v["name"], "gst": first + gstin_check_digit(first), "pan": pan,
                "contact": v["contact"], "email": f"sales@{v['id'].lower()}.example",
                "city": v["city"], "state": v["state"], "kind": kind,
                "trade": None if kind in WORKS else v["type"].split(" /")[0].lower(),
                "goods": [] if kind in WORKS else cats, "works": cats if kind in WORKS else [],
                "cats": cats, "status": STANDING[v["status"]],
                "since": int(v["since"]), "orders": v["orders"], "on_time": v["onTime"],
                **v["scores"],
            }
        )  # fmt: skip
    firms = (
        "INSERT INTO organisations (id, kind, name, status) VALUES (:v, 'vendor', :name, 'active')",
        "INSERT INTO organisation_profiles (org_id, org_kind, legal_name, gstin, pan, city,"
        " state, contact_name, contact_email) VALUES (:v, 'vendor', :name, :gst, :pan, :city,"
        " :state, :contact, :email)",
        "INSERT INTO vendor_profiles (org_id, display_name, gstin, pan, contact_name,"
        " contact_email, city, state, vendor_kind, vendor_type, product_categories,"
        " service_categories, registered_by_org)"
        " VALUES (:v, :name, :gst, :pan, :contact, :email, :city, :state, :kind,"
        " :trade, :goods, :works, :o)",
    )
    known = (
        "INSERT INTO buyer_vendor_relationships (id, org_id, vendor_org_id, buyer_name,"
        " status, initiated_by, categories, created_by, vendor_since)"
        " VALUES (:r, :o, :v, :company, :status, 'buyer', :cats, :by, :since)"
    )
    record = (
        "INSERT INTO vendor_opening_records (org_id, vendor_org_id, orders, price_pct,"
        " delivery_pct, quality_pct, terms_pct, on_time_pct, updated_by) VALUES (:o, :v,"
        " :orders, :price, :delivery, :quality, :terms, :on_time, :by)"
    )
    before = [row for row in rows if row["orders"]]
    with owner_engine().begin() as conn:
        for written in firms if f.first is None else ():
            conn.execute(text(written), rows)
        conn.execute(text(known), [{**row, "company": f.firm.name} for row in rows])
        conn.execute(text(record), before)
    print("Vendors known before:", len(rows))


# When each kind of event happened, by the record it is about ({e} is the event). The records
# carry the story's dates; the events were all written while the database was being filled.
HAPPENED = {
    "requisitions.%": "SELECT created_at FROM requisitions WHERE id = {id}",
    "workflow.request_started": "SELECT least(r.created_at, (SELECT min(acted_at)"
    " - interval '1 day' FROM approval_steps s WHERE s.request_id = r.id))"
    " FROM approval_requests r WHERE id = {id}",
    "workflow.step_%": "SELECT acted_at FROM approval_steps WHERE request_id = {id}"
    " AND step_no = (e.data->>'step_no')::int ORDER BY round DESC LIMIT 1",
    "rfq.created": "SELECT created_at FROM rfqs WHERE id = {id}",
    "rfq.released": "SELECT released_at FROM rfqs WHERE id = {id}",
    "rfq.reminded": "SELECT least(now(), released_at + interval '2 days') FROM rfqs"
    " WHERE id = {id}",
    "quotations.awarded": "SELECT decided_at FROM quotation_awards WHERE rfq_id = {id}"
    " ORDER BY decided_at DESC LIMIT 1",
    "negotiation.finalised": "SELECT finalised_at FROM negotiations WHERE id = {id}",
    "negotiation.%": "SELECT proposed_at + interval '3 hours' * (SELECT count(*) FROM audit_events"
    " b WHERE b.subject_id = e.subject_id AND b.id < e.id) FROM negotiations WHERE id = {id}",
    "purchase_orders.issued": "SELECT issued_at FROM purchase_orders WHERE id = {id}",
    "purchase_orders.closed": "SELECT closed_at FROM purchase_orders WHERE id = {id}",
    "receiving.challan_recorded": "SELECT challan_date + time '10:00' FROM receiving_challans"
    " WHERE id = {id}",
    "receiving.grn_%": "SELECT received_on + time '11:30' FROM receiving_grns WHERE id = {id}",
    "invoices.invoice_submitted": "SELECT submitted_at FROM purchase_invoices WHERE id = {id}",
    "invoices.invoice_paid": "SELECT coalesce(p.paid_on + time '15:00', i.paid_at) FROM"
    " purchase_invoices i LEFT JOIN payables_payments p ON p.id = i.payment_id WHERE i.id = {id}",
    "invoices.%": "SELECT submitted_at + interval '1 day' FROM purchase_invoices WHERE id = {id}",
    "bulk_orders.order_placed": "SELECT created_at FROM bulk_orders WHERE id = {id}",
    "bulk_orders.call_off_released": "SELECT released_at FROM bulk_call_offs"
    " WHERE number = e.data->>'call_off'"
    " AND org_id = e.org_id",
    "service_orders.order_created": "SELECT created_at FROM service_orders WHERE id = {id}",
    "service_orders.order_acknowledged": "SELECT released_at + interval '4 hours'"
    " FROM service_orders WHERE id = {id}",
    "service_orders.order_completed": "SELECT max(created_at) + interval '1 day' FROM ra_bills"
    " WHERE order_id = {id}",
    "service_orders.order_%": "SELECT released_at FROM service_orders WHERE id = {id}",
    "service_orders.equipment_added": "SELECT created_at FROM service_orders WHERE id = {id}",
    "service_orders.ra_bill_submitted": "SELECT created_at FROM ra_bills WHERE id = {id}",
    "service_orders.ra_bill_certified": "SELECT certified_at FROM ra_bills WHERE id = {id}",
    "service_orders.ra_bill_paid": "SELECT coalesce(p.paid_on + time '15:00', b.paid_at) FROM"
    " ra_bills b LEFT JOIN payables_payments p ON p.id = b.payment_id WHERE b.id = {id}",
    "service_orders.%": "SELECT created_at + interval '1 day' FROM ra_bills WHERE id = {id}",
    "payables.payment_%": "SELECT paid_on + time '15:00' FROM payables_payments WHERE id = {id}",
    "payables.bill_%": "SELECT entry_date + time '16:00' FROM ledger_entries WHERE id = {id}",
    "vendors.bank_details_used": "SELECT created_at - interval '60 days' FROM"
    " vendor_bank_accounts WHERE id = {id}",
}
# Where the numbers of bulk orders, call-offs, service orders and their bills are written.
# Those modules number by today's year, which in January is not yet the story's.
NUMBERS = {
    "bulk_orders": "number", "bulk_call_offs": "number", "service_orders": "order_no",
    "ra_bills": "bill_no", "purchase_orders": "source_reference", "approval_requests": "title",
    "notifications": "title, body", "ledger_entries": "particulars",
    "payables_payments": "purpose", "audit_events": "data",
}  # fmt: skip
APPEND_ONLY = ("audit_events", "ledger_entries", "approval_actions")
SET_UP = 75  # days ago: when the company set the system up, which is every other event


def history() -> None:
    """Gives each event in the history log the date of its record, puts them in order, and
    gives every record a number of the story's year."""
    with owner_engine().begin() as conn:
        for table in APPEND_ONLY:
            conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {table}_append_only"))
        for table, columns in NUMBERS.items() if TODAY.year != YEAR else ():
            for c in columns.split(", "):
                to = "jsonb" if c == "data" else "text"
                conn.execute(
                    text(
                        f"UPDATE {table} SET {c} = CAST(regexp_replace(CAST({c} AS text),"  # noqa: S608
                        f" '\\m(BPO|CO|SO|RA)-{TODAY.year}-', '\\1-{YEAR}-', 'g') AS {to})"
                        f" WHERE CAST({c} AS text) ~ '-{TODAY.year}-'"
                    )
                )
        conn.execute(
            text(
                "UPDATE audit_events SET occurred_at = now() - make_interval(days => :d)"
                " + (occurred_at - (SELECT min(occurred_at) FROM audit_events))"
            ),
            {"d": SET_UP},
        )
        # An approval has waited since the signature before it, or since it was asked for.
        conn.execute(
            text(
                "UPDATE approval_actions a SET created_at = least(now(), coalesce("
                "(SELECT s.acted_at FROM approval_steps s WHERE s.request_id = a.request_id"
                " AND s.round = a.round AND s.step_no = a.step_no), CASE a.action"
                " WHEN 'submitted' THEN r.created_at ELSE r.decided_at END, a.created_at))"
                " FROM approval_requests r WHERE r.id = a.request_id"
            )
        )
        dated: list[str] = []
        for kind, when in HAPPENED.items():
            earlier = "".join(f" AND e.action NOT LIKE '{k}'" for k in dated)
            found = when.replace("{id}", "e.subject_id::uuid")
            conn.execute(
                text(
                    f"UPDATE audit_events e SET occurred_at = least(now(), ({found}))"  # noqa: S608
                    f" WHERE e.action LIKE '{kind}'{earlier} AND ({found}) IS NOT NULL"
                )
            )
            dated.append(kind)
        # The log is read by its own numbers, which follow the dates.
        conn.execute(
            text(
                "UPDATE audit_events a SET id = -o.place FROM (SELECT id, row_number() OVER"
                " (ORDER BY occurred_at, id) AS place FROM audit_events) o WHERE o.id = a.id"
            )
        )
        conn.execute(text("UPDATE audit_events SET id = -id"))
        for table in APPEND_ONLY:
            conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {table}_append_only"))


def shown_passwords() -> None:
    """Gives those on the sign-in page the short passwords shown there. Written straight in:
    the system itself accepts no password this short, from anyone."""
    from app.platform.identity.security import hash_password

    made = {p: hash_password(p) for p in set(passwords().values())}
    with owner_engine().begin() as conn:
        done = sum(
            conn.execute(
                text(
                    "UPDATE user_credentials SET password_hash = :h WHERE user_id ="
                    " (SELECT id FROM users WHERE lower(email) = :e)"
                ),
                {"h": made[p], "e": address},
            ).rowcount
            for address, p in passwords().items()
        )
    assert done == len(passwords()), done


def fill(f: Filler) -> uuid.UUID:
    """One company, from its first login to its last bill."""
    print("--", f.firm.name)
    org = company(f)
    prices(f)
    masters(f)
    projects(f)
    rates(f)
    records = {v["id"].lower(): v for v in STORY["vendors"]}
    for s in SELLERS:
        vendor(f, s)
        earlier = records[s.key]
        f.put(
            "admin",
            f"vendors/relationships/{f.ids[f'rel {s.key}']}/opening-record",
            orders=max(earlier["orders"], 1),
            on_time_pct=earlier["onTime"],
            **{f"{part}_pct": score for part, score in earlier["scores"].items()},
        )
    print("Vendors with a login:", len(SELLERS))
    vendor_base(f, org)
    buying(f)
    openings(f)
    services(f)
    stock(f)
    planning(f)
    accounts(f)
    deliver()
    return org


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

    from app.demo import warehouse
    from app.main import create_app

    made: dict[str, uuid.UUID] = {}
    with TestClient(create_app(), base_url="https://demo.invalid") as client:
        first: Filler | None = None
        for firm in FIRMS:
            f = Filler(client, firm, first)
            made[firm.name] = fill(f)
            first = first or f
        history()
        assert first is not None
        warehouse.fill(first)
        registration_cancelled(first, made[first.firm.name])
    shown_passwords()
    with owner_engine().begin() as conn:
        # The one asked about above comes last: with it, the filling is complete.
        for name in sorted(made, key=lambda n: n == COMPANY):
            conn.execute(
                text("UPDATE organisations SET name = :n WHERE id = :i"),
                {"n": name, "i": made[name]},
            )
            # Messages already sent name the company as it was called until now.
            for table, columns in {
                "notifications": ("title", "body"),
                "notification_deliveries": ("title", "message"),
            }.items():
                for c in columns:
                    conn.execute(
                        text(f"UPDATE {table} SET {c} = replace({c}, :was, :n)"),  # noqa: S608
                        {"n": name, "was": being_filled(name)},
                    )
    print("Filled:", ", ".join(made))
    return 0


if __name__ == "__main__":
    sys.exit(main())
