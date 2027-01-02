"""Who can sign in to the demonstration. Nobody here is real: the company, its people and its
vendors are the ones invented for the reference prototype."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

# Every account is made with this one; `seed` then gives those on the sign-in page the
# password shown there. The vendors that are not on the page keep it.
PASSWORD = "meridian-demo-2026"  # noqa: S105 - an invented company, open to everyone
COMPANY = "Meridian Infra & Process Projects Ltd."
CAMPUS_COMPANY = "Meridian Campus Projects Ltd."
STORY: dict[str, Any] = json.loads(
    Path(__file__).with_name("meridian.json").read_text(encoding="utf-8")
)
CAMPUS: dict[str, Any] = json.loads(
    Path(__file__).with_name("campus.json").read_text(encoding="utf-8")
)
EPC, MFG, GEN = "EPC-001", "MFG-002", "DEMO-GEN"
# The kinds of company the sign-in page offers. The first two are the one company that runs
# both projects; the third is a small company of its own.
KINDS = ("epc", "mfg", "gen")
STORES = "Only Stores items"


class Person(NamedTuple):
    key: str
    name: str
    title: str
    role: str
    user_id: str
    password: str
    group: str  # where the sign-in page lists them: company, team or departments
    sees: str
    projects: tuple[str, ...] = (EPC, MFG)
    kinds: tuple[str, ...] = ("epc", "mfg")
    at: str = "meridian.example"


def _company(**also: Any) -> tuple[Person, ...]:
    """Those who work for the whole company."""
    every = "All projects"
    return tuple(
        Person(key, name, title, role, user, password, "company", sees, **also)
        for key, name, title, role, user, password, sees in (
            ("ceo", "Arvind Mehta", "CEO", "ceo", "ceo", "Ceo@123", "Read-only company summary"),
            ("admin", "Rajiv Malhotra", "Super Admin", "super_admin", "admin", "Admin@123", every),
            ("manager", "Meera Iyer", "Procurement Manager", "procurement_manager",
             "procurement", "Proc@123", every),
            ("officer", "Rohan Patel", "Procurement Officer", "procurement_officer",
             "buyer", "Buyer@123", every),
            ("engineer", "Sunita Rao", "Engineering Head", "engineering_head",
             "engineering", "Eng@123", every),
            ("accounts", "Farhan Qureshi", "Accounts / Finance", "accounts_finance",
             "accounts", "Acc@123", every),
        )
    )  # fmt: skip


def _heads(**also: Any) -> tuple[Person, ...]:
    return tuple(
        Person(key, name, f"{of} Department Head", "department_head", user, password,
               "departments", f"Only {of} items", **also)
        for key, name, of, user, password in (
            ("karan", "Karan Shah", "Civil", "civil", "Civil@123"),
            ("vikram", "Vikram Joshi", "Mechanical", "mechanical", "Mech@123"),
            ("isha", "Isha Trivedi", "Piping", "piping", "Pipe@123"),
            ("arjun", "Arjun Nair", "Electrical", "electrical", "Elec@123"),
            ("dev", "Dev Solanki", "EC / IT", "ecit", "Ecit@123"),
            ("rahul", "Rahul Bhatt", "Maintenance", "maintenance", "Maint@123"),
            ("pooja", "Pooja Menon", "Admin", "adminhead", "AdminD@123"),
            ("vivek", "Vivek Pandya", "Stores", "stores", "Stores@123"),
        )
    )  # fmt: skip


def _team(kind: str, project: str, *rows: tuple[str, ...], **also: Any) -> tuple[Person, ...]:
    """The people of one project: key, name, what they are there, role, user ID, password."""
    return tuple(
        Person(key, name, title, role, user, password, "team",
               STORES if role.startswith("store") else "Only this demo project",
               (project,), (kind,), **also)
        for key, name, title, role, user, password in rows
    )  # fmt: skip


PM, ENGINEER, KEEPER, INCHARGE = (
    "project_manager", "engineer_in_charge", "store_manager", "store_in_charge",
)  # fmt: skip
DAHEJ = _team(
    "epc", EPC,
    ("project", "Anil Deshmukh", "Project Manager \u2013 Dahej (EPC)", PM, "pm.dahej", "Dahej@123"),
    ("site", "Ritesh Pawar", "Engineer-in-charge \u2013 Dahej (EPC)", ENGINEER,
     "eng.dahej", "Ritesh@123"),
    ("gohil", "Mahesh Gohil", "Site Engineer \u2013 Dahej Yard A", ENGINEER,
     "site.yarda", "Mahesh@123"),
    ("store", "Bharat Solanki", "Store Manager \u2013 Dahej (EPC)", KEEPER,
     "store.dahej", "Store@123"),
    ("mahesh", "Mahesh Bhatt", "Store In-charge \u2013 Dahej (main store)", INCHARGE,
     "incharge.dahej", "Store@123"),
    ("chirag", "Chirag Modi", "Store In-charge \u2013 Dahej (2nd store)", INCHARGE,
     "incharge.dahej2", "Store@123"),
    ("kiran", "Kiran Vyas", "Store Manager \u2013 Dahej (2nd store)", KEEPER,
     "store.dahej2", "Store@123"),
    ("hetal", "Hetal Shah", "Office Store \u2013 Dahej", KEEPER, "office.dahej", "Store@123"),
    ("jignesh", "Jignesh Rana", "Service Coordinator \u2013 Dahej", KEEPER,
     "svc.dahej", "Store@123"),
)  # fmt: skip
HALOL = _team(
    "mfg", MFG,
    ("meenal", "Meenal Joshi", "Engineer-in-charge \u2013 Halol (Mfg)", ENGINEER,
     "eng.halol", "Meenal@123"),
    ("nilesh", "Nilesh Rana", "Site Engineer \u2013 Halol Bay 4", ENGINEER,
     "site.bay4", "Nilesh@123"),
    ("neha", "Neha Kulkarni", "Project Manager \u2013 Halol (Mfg)", PM, "pm.halol", "Halol@123"),
    ("imran", "Imran Shaikh", "Store Manager \u2013 Halol (Mfg)", KEEPER,
     "store.halol", "Store@123"),
    ("imtiyaz", "Imtiyaz Khan", "Store In-charge \u2013 Halol (main store)", INCHARGE,
     "incharge.halol", "Store@123"),
    ("dhaval", "Dhaval Pandya", "Store In-charge \u2013 Halol (2nd store)", INCHARGE,
     "incharge.halol2", "Store@123"),
    ("sanjay", "Sanjay Gohil", "Store Manager \u2013 Halol (2nd store)", KEEPER,
     "store.halol2", "Store@123"),
    ("poojam", "Pooja Mehta", "Office Store \u2013 Halol", KEEPER, "office.halol", "Store@123"),
    ("naresh", "Naresh Patel", "Service Coordinator \u2013 Halol", KEEPER,
     "svc.halol", "Store@123"),
)  # fmt: skip
EVERYONE = _company() + DAHEJ + HALOL + _heads()
KEY_OF = {p.name: p.key for p in EVERYONE}

_THERE: dict[str, Any] = {"at": "campus.meridian.example"}
_ALL: dict[str, Any] = {"projects": (GEN,), "kinds": ("gen",), **_THERE}
# The third company: the same head office people, with a project and a team of its own.
CAMPUS_PEOPLE = _company(**_ALL) + _team(
    "gen", GEN,
    ("project", "Sanjay Kapoor", "Project Manager \u2013 Campus (Generic contractor)", PM,
     "pm.campus", "Campus@123"),
    ("site", "Kunal Shah", "Engineer-in-charge \u2013 Campus (Generic)", ENGINEER,
     "eng.campus", "Kunal@123"),
    ("store", "Dinesh Parmar", "Store Manager \u2013 Campus (Generic)", KEEPER,
     "store.campus", "Store@123"),
    ("incharge", "Vipul Shah", "Store In-charge \u2013 Campus (main store)", INCHARGE,
     "incharge.campus", "Store@123"),
    ("incharge2", "Anjali Rao", "Store In-charge \u2013 Campus (2nd store)", INCHARGE,
     "incharge.campus2", "Store@123"),
    ("store2", "Rakesh Soni", "Store Manager \u2013 Campus (2nd store)", KEEPER,
     "store.campus2", "Store@123"),
    ("office", "Alpa Desai", "Office Store \u2013 Campus", KEEPER, "office.campus", "Store@123"),
    ("desk", "Mitesh Joshi", "Service Coordinator \u2013 Campus", KEEPER,
     "svc.campus", "Store@123"),
    **_THERE,
) + _heads(**_ALL)  # fmt: skip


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
    return f"{person.key}@{person.at}"


def seller_email(seller: Seller) -> str:
    return f"sales@{seller.key}.example"


# The one vendor on the sign-in page.
VENDOR, VENDOR_ID, VENDOR_PASSWORD = "v001", "vendor", "Vendor@123"


def passwords() -> dict[str, str]:
    """The password of each account on the sign-in page, by its e-mail."""
    shown = {email(p): p.password for p in EVERYONE + CAMPUS_PEOPLE}
    vendor = next(s for s in SELLERS if s.key == VENDOR)
    return {**shown, seller_email(vendor): VENDOR_PASSWORD}


def logins() -> list[dict[str, Any]]:
    """What the sign-in page shows. `kinds` says for which kinds of company."""
    ours = [
        {"kinds": list(p.kinds), "group": p.group, "company": company, "role": p.title,
         "name": p.name, "user_id": p.user_id, "identifier": email(p), "password": p.password,
         "sees": p.sees}
        for company, people in ((COMPANY, EVERYONE), (CAMPUS_COMPANY, CAMPUS_PEOPLE))
        for p in people
    ]  # fmt: skip
    vendor = next(s for s in SELLERS if s.key == VENDOR)
    outside = {
        "kinds": list(KINDS), "group": "external", "company": vendor.company, "role": "Vendor",
        "name": vendor.company, "user_id": VENDOR_ID, "identifier": seller_email(vendor),
        "password": VENDOR_PASSWORD, "sees": "Own RFQs, POs, invoices",
    }  # fmt: skip
    return [*ours, outside]
