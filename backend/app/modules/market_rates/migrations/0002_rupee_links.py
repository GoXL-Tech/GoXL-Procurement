"""market_rates: a rupee market rate from the official index (founder, MR-1, 10 Dec 2026)

market_rate_links: each company links a material (Material Master item) to one item of the
official price index, from a starting month. Its rupee market rate is the material's
Material Master benchmark rate (or a starting rate the company types in) moved by the
index since that month: rate x index now / index at the start. The company can change or
remove the link at any time; every change is in the audit log.

Revision ID: mkt_0002
Revises: mkt_0001
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "mkt_0002"
down_revision = "mkt_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE market_rate_links (
          org_id uuid NOT NULL REFERENCES organisations (id),
          item_id uuid NOT NULL,
          commodity_code varchar(20) NOT NULL,
          base_month date NOT NULL CHECK (extract(day FROM base_month) = 1),
          base_rate_paise bigint CHECK (base_rate_paise > 0),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, item_id)
        );
        """
    )
    op.execute(
        enable_rls(
            "market_rate_links",
            {
                "market_rate_links_tenant_select": ("SELECT", TENANT),
                "market_rate_links_tenant_insert": ("INSERT", TENANT),
                "market_rate_links_tenant_update": ("UPDATE", TENANT),
                "market_rate_links_tenant_delete": ("DELETE", TENANT),
            },
        )
    )
    op.execute(grant_app("market_rate_links", ["SELECT", "INSERT", "UPDATE", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE market_rate_links;")
