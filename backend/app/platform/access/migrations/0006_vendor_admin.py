"""access: Vendor Admin role — several users per vendor company (vendors module)

The person who registers or claims a vendor account becomes its Vendor Admin and may add,
disable and re-enable colleagues (`vendors.team.manage`). Every vendor user keeps the
Vendor role. Existing vendor users (one per vendor so far) become Vendor Admins.

Revision ID: acc_0006
Revises: acc_0005
Create Date: 2026-11-25
"""

from alembic import op

revision = "acc_0006"
down_revision = "acc_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO system_roles (code, name, org_kind, source) VALUES
          ('vendor_admin', 'Vendor Admin', 'vendor',
           'Aarya 25 Nov 2026: several users per vendor company')
        ON CONFLICT DO NOTHING;
        INSERT INTO role_default_permissions (role_code, permission_id, source) VALUES
          ('vendor_admin', 'vendors.team.manage', 'manage the vendor company''s own users')
        ON CONFLICT DO NOTHING;
        INSERT INTO user_roles (org_id, user_id, role_code)
          SELECT org_id, user_id, 'vendor_admin' FROM user_roles WHERE role_code = 'vendor'
        ON CONFLICT DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM user_roles WHERE role_code = 'vendor_admin';"
        " DELETE FROM role_default_permissions WHERE role_code = 'vendor_admin';"
        " DELETE FROM system_roles WHERE code = 'vendor_admin';"
    )
