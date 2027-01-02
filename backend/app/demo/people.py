"""Who can sign in to the demonstration. Nobody here is real: the company, its people and its
vendors are the ones invented for the reference prototype."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

PASSWORD = "meridian-demo-2026"  # noqa: S105 - shown on the sign-in page, on purpose
COMPANY = "Meridian Infra & Process Projects Ltd."
STORY: dict[str, Any] = json.loads(
    Path(__file__).with_name("meridian.json").read_text(encoding="utf-8")
)
EPC, MFG = "EPC-001", "MFG-002"


class Person(NamedTuple):
    key: str
    name: str
    title: str
    role: str
    sees: str
    projects: tuple[str, ...] = (EPC, MFG)


# Those shown on the sign-in page.
STAFF = (
    Person("admin", "Rajiv Malhotra", "Super Admin", "super_admin",
           "Everything, and all settings"),
    Person("ceo", "Arvind Mehta", "CEO", "ceo", "CEO summary, big approvals, savings"),
    Person("manager", "Meera Iyer", "Procurement Manager", "procurement_manager",
           "RFQs, negotiation, awards, vendors"),
    Person("officer", "Rohan Patel", "Procurement Officer", "procurement_officer",
           "Daily buying: RFQs, orders, vendors"),
    Person("project", "Anil Deshmukh", "Project Manager", "project_manager",
           "The Dahej project, and first approval", (EPC,)),
    Person("engineer", "Sunita Rao", "Engineering Head", "engineering_head",
           "Technical approval, materials"),
    Person("site", "Ritesh Pawar", "Engineer in Charge", "engineer_in_charge",
           "Asks for material, certifies work", (EPC,)),
    Person("store", "Bharat Solanki", "Store Manager", "store_manager",
           "Challans, goods received, stock", (EPC,)),
    Person("accounts", "Farhan Qureshi", "Accounts / Finance", "accounts_finance",
           "Invoices, payables, payments, GST"),
)  # fmt: skip
# The rest of the company. They can sign in too, with the same password.
OTHERS = (
    Person("neha", "Neha Kulkarni", "Project Manager", "project_manager", "", (MFG,)),
    Person("meenal", "Meenal Joshi", "Engineer in Charge", "engineer_in_charge", "", (MFG,)),
    Person("imran", "Imran Shaikh", "Store Manager", "store_manager", "", (MFG,)),
    Person("mahesh", "Mahesh Bhatt", "Store In-charge", "store_in_charge", "", (EPC,)),
    Person("chirag", "Chirag Modi", "Store In-charge", "store_in_charge", "", (EPC,)),
    Person("imtiyaz", "Imtiyaz Khan", "Store In-charge", "store_in_charge", "", (MFG,)),
    Person("dhaval", "Dhaval Pandya", "Store In-charge", "store_in_charge", "", (MFG,)),
    Person("karan", "Karan Shah", "Head of Civil", "department_head", ""),
    Person("vikram", "Vikram Joshi", "Head of Mechanical", "department_head", ""),
    Person("isha", "Isha Trivedi", "Head of Piping", "department_head", ""),
    Person("arjun", "Arjun Nair", "Head of Electrical", "department_head", ""),
    Person("dev", "Dev Solanki", "Head of EC / IT", "department_head", ""),
    Person("rahul", "Rahul Bhatt", "Head of Maintenance", "department_head", ""),
    Person("pooja", "Pooja Menon", "Head of Admin", "department_head", ""),
)
EVERYONE = STAFF + OTHERS
KEY_OF = {p.name: p.key for p in EVERYONE}


class Seller(NamedTuple):
    key: str
    company: str
    contact: str
    city: str
    state: str
    kind: str
    trade: str | None
    categories: tuple[str, ...]


def _seller(v: dict[str, Any]) -> Seller:
    kind = {"Contractor": "contractor", "Service Provider": "service_provider"}
    trade = v["type"].split(" /")[0].lower()
    works = v["type"] in kind
    return Seller(
        v["id"].lower(), v["name"], v["contact"], v["city"], v["state"],
        kind.get(v["type"], "material_supplier"), None if works else trade, tuple(v["cats"]),
    )  # fmt: skip


SELLERS = tuple(_seller(v) for v in STORY["vendors"])


def email(person: Person) -> str:
    return f"{person.key}@meridian.example"


def seller_email(seller: Seller) -> str:
    return f"sales@{seller.key}.example"


def logins() -> list[dict[str, str]]:
    """What the sign-in page shows."""
    ours = [
        {"group": COMPANY, "role": p.title, "name": p.name, "identifier": email(p),
         "password": PASSWORD, "sees": p.sees}
        for p in STAFF
    ]  # fmt: skip
    shown = {s.key: s for s in SELLERS}
    vendors = [
        {"group": "Vendors", "role": s.company, "name": s.contact, "identifier": seller_email(s),
         "password": PASSWORD, "sees": "Vendor portal: RFQs, quotes, orders, bills"}
        for s in (shown["v001"], shown["v015"], shown["v257"])
    ]  # fmt: skip
    return ours + vendors
