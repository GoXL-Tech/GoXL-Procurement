"""Who can sign in to the demonstration. Nobody here is real."""

from __future__ import annotations

from typing import NamedTuple

PASSWORD = "narmada-demo-2026"  # noqa: S105 - shown on the sign-in page, on purpose
COMPANY = "Narmada Infra Projects"


class Person(NamedTuple):
    key: str
    name: str
    title: str
    role: str
    sees: str


STAFF = (
    Person("admin", "Anita Rao", "Super Admin", "super_admin", "Everything, and all settings"),
    Person("ceo", "Vikram Desai", "CEO", "ceo", "CEO summary, big approvals, savings"),
    Person("manager", "Prakash Menon", "Procurement Manager", "procurement_manager",
           "RFQs, negotiation, awards, vendors"),
    Person("officer", "Omkar Shah", "Procurement Officer", "procurement_officer",
           "Daily buying: RFQs, orders, vendors"),
    Person("project", "Meera Joshi", "Project Manager", "project_manager",
           "The projects, and first approval"),
    Person("engineer", "Esha Kulkarni", "Engineering Head", "engineering_head",
           "Technical approval, materials"),
    Person("site", "Ravi Patel", "Engineer in Charge", "engineer_in_charge",
           "Asks for material, certifies work"),
    Person("store", "Sunil Yadav", "Store Manager", "store_manager",
           "Challans, goods received, stock"),
    Person("accounts", "Farah Khan", "Accounts / Finance", "accounts_finance",
           "Invoices, payables, payments, GST"),
)  # fmt: skip


class Seller(NamedTuple):
    key: str
    company: str
    contact: str
    city: str
    state: str
    kind: str
    trade: str
    categories: tuple[str, ...]


# The two shown on the sign-in page come first.
SELLERS = (
    Seller("shakti", "Shakti Cement Depot", "Asha Trivedi", "Vadodara", "Gujarat",
           "material_supplier", "stockist", ("Cement",)),
    Seller("balaji", "Shree Balaji Steels Pvt Ltd", "Mehul Shah", "Ahmedabad", "Gujarat",
           "material_supplier", "distributor", ("Structural Steel", "Reinforcement Steel")),
    Seller("hindustan", "Hindustan Cement Ltd", "Kiran Bhatt", "Surat", "Gujarat",
           "material_supplier", "manufacturer", ("Cement",)),
    Seller("kalinga", "Kalinga Steel Traders", "Dev Mohanty", "Raipur", "Chhattisgarh",
           "material_supplier", "trader", ("Structural Steel", "Reinforcement Steel")),
    Seller("omsteel", "Om Steel Enterprises", "Rohit Jain", "Rajkot", "Gujarat",
           "material_supplier", "stockist", ("Structural Steel", "Reinforcement Steel")),
    Seller("aravali", "Aravali Cables & Conductors", "Neha Sethi", "Jaipur", "Rajasthan",
           "material_supplier", "manufacturer", ("Cables & Conductors", "Aluminium & Copper")),
    Seller("sunrise", "Sunrise Wire & Cable Co.", "Imran Shaikh", "Vapi", "Gujarat",
           "material_supplier", "distributor", ("Cables & Conductors", "Aluminium & Copper")),
    Seller("himalaya", "Himalaya Valve Corporation", "Gita Rawat", "Dehradun", "Uttarakhand",
           "material_supplier", "manufacturer", ("Valves", "Piping & Fittings")),
    Seller("apex", "Apex Valves & Fittings", "Joseph D'Souza", "Mumbai", "Maharashtra",
           "material_supplier", "distributor", ("Valves", "Piping & Fittings")),
    Seller("petro", "Gujarat Petro Distributors", "Hetal Desai", "Bharuch", "Gujarat",
           "material_supplier", "distributor", ("Fuel & Lubricants",)),
    Seller("modern", "Modern Petro Co.", "Yusuf Khatri", "Surat", "Gujarat",
           "material_supplier", "trader", ("Fuel & Lubricants",)),
    Seller("western", "Western India Cement Dealers", "Pooja Mehta", "Rajkot", "Gujarat",
           "material_supplier", "stockist", ("Cement",)),
    Seller("nirman", "Nirman Shuttering & Civil Works", "Bharat Solanki", "Vadodara", "Gujarat",
           "contractor", "fabricator", ("Structural Steel",)),
)  # fmt: skip


def email(person: Person) -> str:
    return f"{person.key}@narmada.example"


def seller_email(seller: Seller) -> str:
    return f"sales@{seller.key}.example"


def logins() -> list[dict[str, str]]:
    """What the sign-in page shows."""
    ours = [
        {"group": COMPANY, "role": p.title, "name": p.name, "identifier": email(p),
         "password": PASSWORD, "sees": p.sees}
        for p in STAFF
    ]  # fmt: skip
    vendors = [
        {"group": "Vendors", "role": s.company, "name": s.contact, "identifier": seller_email(s),
         "password": PASSWORD, "sees": "Vendor portal: RFQs, quotes, orders, bills"}
        for s in (SELLERS[0], SELLERS[1], SELLERS[-1])
    ]  # fmt: skip
    return ours + vendors
