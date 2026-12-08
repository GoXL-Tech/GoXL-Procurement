"""market_rates: official price indices every company reads (Market Rate Intelligence)

The figures are public and the same for every company, so they are kept once, not per
company: every company may read them, and only the Platform Administrator (GoXL) may load
them. A file is an import: its points are append-only, and a wrong file is taken out by
recording a removal with a reason. The newest import still in force is what everyone reads.

Revision ID: mkt_0001
Revises:
Create Date: 2026-12-08
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "mkt_0001"
down_revision = None
branch_labels = ("market_rates",)
depends_on = ("org_0001", "core_0001")

TABLES = ("market_rate_imports", "market_rate_import_removals", "market_rate_points")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE market_rate_imports (
          id uuid PRIMARY KEY,
          source varchar(20) NOT NULL,
          sha256 bytea NOT NULL CHECK (length(sha256) = 32),
          filename varchar(255) NOT NULL,
          first_month date NOT NULL,
          last_month date NOT NULL,
          commodities integer NOT NULL CHECK (commodities > 0),
          imported_by uuid NOT NULL,
          imported_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_market_rate_file UNIQUE (source, sha256),
          CHECK (first_month <= last_month)
        );
        CREATE TRIGGER market_rate_imports_append_only
          BEFORE UPDATE OR DELETE ON market_rate_imports
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE market_rate_import_removals (
          import_id uuid PRIMARY KEY REFERENCES market_rate_imports (id),
          reason varchar(500) NOT NULL CHECK (btrim(reason) <> ''),
          removed_by uuid NOT NULL,
          removed_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TRIGGER market_rate_import_removals_append_only
          BEFORE UPDATE OR DELETE ON market_rate_import_removals
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE market_rate_points (
          import_id uuid NOT NULL REFERENCES market_rate_imports (id),
          commodity_code varchar(20) NOT NULL,
          month date NOT NULL CHECK (extract(day FROM month) = 1),
          value numeric(10, 1) NOT NULL CHECK (value > 0),
          PRIMARY KEY (import_id, commodity_code, month)
        );
        CREATE TRIGGER market_rate_points_append_only
          BEFORE UPDATE OR DELETE ON market_rate_points
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    for table in TABLES:
        op.execute(
            enable_rls(
                table,
                {
                    f"{table}_everyone_select": ("SELECT", "true"),
                    f"{table}_platform_insert": ("INSERT", "app_is_platform()"),
                },
            )
        )
        op.execute(grant_app(table, ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute("DROP TABLE market_rate_points, market_rate_import_removals, market_rate_imports")
