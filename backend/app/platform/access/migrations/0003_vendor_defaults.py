"""access: default permissions for the vendors module (Phase 1, PR 7)

Only defaults the founder documents (docs/founder-requirements/permission-gap-register.md):
- Super Admin approves the buyer's vendor relationships (ADR-0003, founder review 22 Nov)
  and verifies/browses vendors (JM p.5 role table: "verifies vendors"); it also holds
  view and invite so it can delegate them to procurement staff.
- Platform Administrator performs global vendor verification, Layer A (ADR-0003/0004).
- Vendor reaches only its own vendor profile and relationships (JM p.5: "Vendor Portal
  only").

Permissions of uninstalled modules are ignored by the resolver, so these rows are inert
in a build without the vendors module.

Revision ID: acc_0003
Revises: acc_0002
Create Date: 2026-11-24
"""

from alembic import op

revision = "acc_0003"
down_revision = "acc_0002"
branch_labels = None
depends_on = None

DEFAULTS = [
    ("super_admin", "vendors.view", "JM p.5: Super Admin verifies vendors"),
    ("super_admin", "vendors.manage", "JM p.5: Super Admin verifies vendors"),
    (
        "super_admin",
        "vendors.relationship.approve",
        "ADR-0003; founder review 22 Nov: buyer-specific vendor approval",
    ),
    ("platform_administrator", "vendors.verify", "ADR-0003/0004: global vendor verification"),
    ("vendor", "vendors.profile.manage", "JM p.5: Vendor - Vendor Portal only"),
]


def upgrade() -> None:
    values = ",\n".join(f"('{r}', '{p}', '{s}')" for r, p, s in DEFAULTS)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    perms = ", ".join(f"'{p}'" for _, p, _ in DEFAULTS)
    op.execute(f"DELETE FROM role_default_permissions WHERE permission_id IN ({perms});")
