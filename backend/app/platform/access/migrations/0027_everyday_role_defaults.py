"""access: the everyday rights of each role (role-screen-access.md, both tables)

Seven modules were built without their rows, so in a new company only the Super Admin could
open projects, materials, services, requisitions, RFQs, comparisons and orders. This adds
exactly what the two tables say. Who sees *every* project follows "Who sees every project"
in the same file: everyone except the Project Manager, the Engineer-in-charge, the
Department Head and the store roles.

It also applies founder answer O-10 (11 Dec 2026): only the Super Admin decides a tender
clause, so the seven roles of acc_0014 lose `capex.tender.review`.

Revision ID: acc_0027
Revises: acc_0026
Create Date: 2027-01-02
"""

from alembic import op

revision = "acc_0027"
down_revision = "acc_0026"
branch_labels = None
depends_on = None

SOURCE = "role-screen-access.md, screen and action tables"
CEO, PM, PO, PRJ = "ceo", "procurement_manager", "procurement_officer", "project_manager"
EIC, EH, EO, DH = (
    "engineer_in_charge",
    "engineering_head",
    "engineering_officer",
    "department_head",
)
AF, SM, SI = "accounts_finance", "store_manager", "store_in_charge"
EVERYONE = (CEO, PM, PO, PRJ, EIC, EH, EO, DH, AF, SM, SI)
ENGINEERS = (PRJ, EIC, EH, EO, DH)
DEFAULTS = {
    "projects.view": EVERYONE,
    "projects.view_all": (CEO, PM, PO, EH, EO, AF),
    "materials.view": (PM, PO, *ENGINEERS, SM),
    "services.view": (PM, PO, *ENGINEERS),
    "requisitions.view": (CEO, PM, PO, *ENGINEERS, AF, SM),
    "requisitions.view_all": (CEO, PM, PO, EH, EO, AF),
    "requisitions.raise": (*ENGINEERS, SM),
    "rfq.view": (CEO, PM, PO, AF),
    "rfq.view_all": (CEO, PM, PO, AF),
    "rfq.create": (PM, PO),
    "rfq.release": (PM,),
    "quotations.view": (PM, PO, EIC, EH),
    "quotations.view_all": (PM, PO, EH),
    "quotations.award": (PM,),
    "purchase_orders.view": EVERYONE,
    "purchase_orders.view_all": (CEO, PM, PO, EH, EO, AF),
    "purchase_orders.cancel": (PM,),
}
REVIEWED = (CEO, PM, PRJ, EIC, EH, EO, DH)


def _insert(defaults: dict[str, tuple[str, ...]], source: str) -> None:
    values = ", ".join(
        f"('{r}', '{p}', '{source}')" for p, roles in defaults.items() for r in roles
    )
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def upgrade() -> None:
    _insert(DEFAULTS, SOURCE)
    op.execute("DELETE FROM role_default_permissions WHERE permission_id = 'capex.tender.review';")


def downgrade() -> None:
    ids = ", ".join(f"'{p}'" for p in DEFAULTS)
    op.execute(f"DELETE FROM role_default_permissions WHERE permission_id IN ({ids});")
    _insert({"capex.tender.review": REVIEWED}, "role-screen-access.md: Tender & Project Plan")
