"""access: Service Orders defaults (role-screen-access.md, prototype PERM / ACT)

- See service orders (`service_orders.view`): CEO, Procurement Manager and Officer, Project
  Manager, Engineer-in-charge, Engineering Head, Accounts / Finance (PERM "services").
- Create and release (`service_orders.create`): Procurement Manager and Officer, Project
  Manager (ACT "svc_create").
- Certify RA bills (`service_orders.certify`): Procurement Manager, Engineering Head,
  Project Manager, Engineer-in-charge (ACT "svc_cert").
- Approve RA bills (`service_orders.approve`): Engineering Head, Project Manager (ACT
  "svc_approve").

Revision ID: acc_0009
Revises: acc_0008
Create Date: 2026-12-03
"""

from alembic import op

revision = "acc_0009"
down_revision = "acc_0008"
branch_labels = None
depends_on = None

VIEW = ("ceo", "procurement_manager", "procurement_officer", "project_manager",
        "engineer_in_charge", "engineering_head", "accounts_finance")  # fmt: skip
ROWS = [
    *[(r, "service_orders.view", "prototype PERM: services") for r in VIEW],
    *[
        (r, "service_orders.create", "prototype ACT: svc_create")
        for r in ("procurement_manager", "procurement_officer", "project_manager")
    ],
    *[
        (r, "service_orders.certify", "prototype ACT: svc_cert")
        for r in (
            "procurement_manager",
            "engineering_head",
            "project_manager",
            "engineer_in_charge",
        )
    ],
    *[
        (r, "service_orders.approve", "prototype ACT: svc_approve")
        for r in ("engineering_head", "project_manager")
    ],
]


def upgrade() -> None:
    values = ", ".join(f"('{r}', '{p}', '{src}; role-screen-access.md')" for r, p, src in ROWS)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    for role, permission, _ in ROWS:
        op.execute(
            "DELETE FROM role_default_permissions"
            f" WHERE role_code = '{role}' AND permission_id = '{permission}';"
        )
