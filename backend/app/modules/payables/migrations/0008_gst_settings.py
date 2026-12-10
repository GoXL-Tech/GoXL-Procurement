"""payables: the company's GST return frequency and its GST data provider (founder, G1)

Founder decision G1 (10 Dec 2026): the company picks whether it files GST returns monthly
or quarterly (QRMP), and the GST portal is reached through a licensed GST Suvidha Provider
(GSP). gst_settings keeps both, one row per company; no row = monthly, no provider. The
provider is only recorded until its connection is built (it needs the provider's paid API
account); until then GSTR-2B is uploaded by hand.

Revision ID: pay_0008
Revises: pay_0007
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pay_0008"
down_revision = "pay_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE gst_settings (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          filing_frequency varchar(10) NOT NULL
            CHECK (filing_frequency IN ('monthly', 'quarterly')),
          gsp_provider varchar(30)
            CHECK (gsp_provider IN ('cleartax', 'masters_india', 'iris', 'cygnet', 'other')),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        enable_rls(
            "gst_settings",
            {
                "gst_settings_tenant_select": ("SELECT", TENANT),
                "gst_settings_tenant_insert": ("INSERT", TENANT),
                "gst_settings_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("gst_settings", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE gst_settings;")
