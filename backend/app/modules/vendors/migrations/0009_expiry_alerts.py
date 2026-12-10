"""vendors: who at the company is alerted about expiring vendor certificates (V10)

Founder decision V10 (10 Dec 2026): a vendor certificate (GST certificate, PAN card,
ISO and other certificates with an expiry date) is alerted one month before it expires,
at two levels - the vendor's own team, and the managers the company chooses. This table
holds the company's choice: roles and / or named people. No row = the Procurement
Manager (the role that checks vendors, V6).

Revision ID: ven_0009
Revises: ven_0008
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "ven_0009"
down_revision = "ven_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE vendor_alert_settings (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          expiry_alert_roles text[] NOT NULL DEFAULT ARRAY['procurement_manager'],
          expiry_alert_users uuid[] NOT NULL DEFAULT '{}',
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK (cardinality(expiry_alert_roles) <= 20),
          CHECK (cardinality(expiry_alert_users) <= 50)
        );
        """
    )
    op.execute(
        enable_rls(
            "vendor_alert_settings",
            {
                "vendor_alert_settings_tenant_select": ("SELECT", TENANT),
                "vendor_alert_settings_tenant_insert": ("INSERT", TENANT),
                "vendor_alert_settings_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("vendor_alert_settings", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE vendor_alert_settings;")
