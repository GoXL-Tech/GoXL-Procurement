"""materials: bulk imports, the quantity ledger and purchase price history.

- material_imports: one record per uploaded sheet. The rows that passed the checks are
  kept with the record and **nothing reaches the catalogue until a person confirms** them
  (specification, behaviour 3). The errors are kept too, so the person can see which rows
  were refused and why.
- material_quantity_ledger: how much of a material on a project has been ordered, received
  or cancelled. Append-only, one row per source event, so the same event counted twice
  changes nothing. **Nothing fills it yet**: the purchase-order and goods-receipt modules
  are not built, and this phase invents no purchase data.
- material_price_history: what was actually paid, per material. Append-only, one row per
  source event. Only prices from orders raised inside the suite are ever stored (BRG-M7),
  and reading it needs the separate `materials.price_history` licence.

`material_project_lines` gains a unique key on (org_id, id) so a ledger row can name the
company as well as the line it belongs to, as the other tables already do.

Revision ID: mat_0002
Revises: mat_0001
Create Date: 2026-12-01
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "mat_0002"
down_revision = "mat_0001"
branch_labels = None
depends_on = ("doc_0001",)

IMPORT_KINDS = "('items', 'project_lines')"
IMPORT_STATUSES = "('checked', 'applied', 'cancelled')"
LEDGER_KINDS = "('ordered', 'received', 'cancelled')"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE material_project_lines
          ADD CONSTRAINT uq_material_project_lines_org_id UNIQUE (org_id, id);

        CREATE TABLE material_imports (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            kind varchar(16) NOT NULL,
            project_id uuid,
            document_id uuid REFERENCES documents (id),
            filename varchar(200) NOT NULL,
            status varchar(12) NOT NULL DEFAULT 'checked',
            rows_total integer NOT NULL DEFAULT 0,
            rows_accepted integer NOT NULL DEFAULT 0,
            rows_rejected integer NOT NULL DEFAULT 0,
            errors jsonb NOT NULL DEFAULT '[]',
            accepted_rows jsonb NOT NULL DEFAULT '[]',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            decided_at timestamptz,
            decided_by uuid,
            CONSTRAINT ck_material_imports_kind CHECK (kind IN {IMPORT_KINDS}),
            CONSTRAINT ck_material_imports_status CHECK (status IN {IMPORT_STATUSES}),
            -- A sheet of project rates must say which project it is for.
            CONSTRAINT ck_material_imports_project
                CHECK (kind = 'items' OR project_id IS NOT NULL),
            CONSTRAINT ck_material_imports_counts CHECK (
                rows_total >= 0 AND rows_accepted >= 0 AND rows_rejected >= 0
                AND rows_accepted + rows_rejected <= rows_total
            )
        );
        CREATE INDEX ix_material_imports_recent
          ON material_imports (org_id, created_at DESC, id DESC);

        CREATE TABLE material_quantity_ledger (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            project_line_id uuid NOT NULL,
            kind varchar(12) NOT NULL,
            qty numeric(18, 4) NOT NULL,
            source_module varchar(64) NOT NULL,
            source_event_id varchar(120) NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_material_quantity_ledger_line FOREIGN KEY (org_id, project_line_id)
                REFERENCES material_project_lines (org_id, id),
            CONSTRAINT ck_material_quantity_ledger_kind CHECK (kind IN {LEDGER_KINDS}),
            CONSTRAINT ck_material_quantity_ledger_qty CHECK (qty > 0),
            -- One row per event: the same event twice is counted once.
            CONSTRAINT uq_material_quantity_ledger_event UNIQUE (org_id, source_event_id)
        );
        CREATE INDEX ix_material_quantity_ledger_line
          ON material_quantity_ledger (org_id, project_line_id, kind);

        CREATE TABLE material_price_history (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            item_id uuid NOT NULL,
            project_id uuid,
            unit_rate_paise bigint NOT NULL,
            po_ref varchar(64),
            source_module varchar(64) NOT NULL,
            source_event_id varchar(120) NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_material_price_history_item FOREIGN KEY (org_id, item_id)
                REFERENCES material_items (org_id, id),
            CONSTRAINT ck_material_price_history_rate CHECK (unit_rate_paise >= 0),
            CONSTRAINT uq_material_price_history_event UNIQUE (org_id, source_event_id)
        );
        CREATE INDEX ix_material_price_history_item
          ON material_price_history (org_id, item_id, recorded_at DESC);
        """
    )
    # An import record changes status when a person confirms or cancels it.
    op.execute(enable_rls("material_imports", {"material_imports_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("material_imports", ["SELECT", "INSERT", "UPDATE"]))
    # The ledger and the price history are append-only: a past fact is never rewritten.
    for table in ("material_quantity_ledger", "material_price_history"):
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        op.execute(grant_app(table, ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute(
        "DROP TABLE material_price_history;"
        " DROP TABLE material_quantity_ledger;"
        " DROP TABLE material_imports;"
        " ALTER TABLE material_project_lines DROP CONSTRAINT uq_material_project_lines_org_id;"
    )
