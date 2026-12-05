"""inventory: stores and sites, stock, fixed assets, reusable material (Inventory & Assets)

Prototype "Inventory & Assets" and "Department Views - Stores": a store belongs to a
project and has a manager and a separate in-charge. Stock is held per store and item; every
movement is an append-only ledger line and the item row keeps the balance and the weighted
average rate. The project is checked by the module through projects.public (no
foreign key, so this branch does not depend on the projects branch). Assets and reusable lots keep their current state on the row and every change
in an append-only event table.

Revision ID: inv_0001
Revises:
Create Date: 2026-12-05
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "inv_0001"
down_revision = None
branch_labels = ("inventory",)
depends_on = ("org_0001", "core_0001")

MUTABLE = (
    "inventory_stores",
    "inventory_stock_items",
    "inventory_assets",
    "inventory_reusable_lots",
)
APPEND_ONLY = ("inventory_stock_moves", "inventory_asset_events", "inventory_reusable_events")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE inventory_stores (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL,
          name varchar(120) NOT NULL CHECK (btrim(name) <> ''),
          kind varchar(40) NOT NULL,
          manager_user_id uuid,
          in_charge_user_id uuid,
          active boolean NOT NULL DEFAULT true,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX uq_inventory_store_name
          ON inventory_stores (org_id, project_id, lower(name));

        CREATE TABLE inventory_stock_items (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          store_id uuid NOT NULL REFERENCES inventory_stores (id),
          item_code varchar(40) NOT NULL,
          material_item_id uuid,
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,
          hsn_code varchar(8),
          rate_paise bigint NOT NULL CHECK (rate_paise >= 0),
          min_qty numeric(18, 3) NOT NULL DEFAULT 0 CHECK (min_qty >= 0),
          qty numeric(18, 3) NOT NULL DEFAULT 0 CHECK (qty >= 0),
          last_moved_on date,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_inventory_stock_item UNIQUE (store_id, item_code)
        );
        CREATE INDEX ix_inventory_stock_code ON inventory_stock_items (org_id, item_code);

        CREATE TABLE inventory_stock_moves (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          stock_item_id uuid NOT NULL REFERENCES inventory_stock_items (id),
          kind varchar(16) NOT NULL CHECK (kind IN ('opening', 'receipt', 'issue', 'return',
            'transfer_out', 'transfer_in', 'adjust')),
          qty numeric(18, 3) NOT NULL CHECK (qty <> 0),
          rate_paise bigint NOT NULL CHECK (rate_paise >= 0),
          balance_after numeric(18, 3) NOT NULL CHECK (balance_after >= 0),
          party varchar(160),
          reference varchar(160),
          note varchar(500),
          transfer_id uuid,
          source_module varchar(40),
          source_event_id varchar(200),
          moved_on date NOT NULL,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_inventory_moves_item ON inventory_stock_moves (stock_item_id, created_at);
        CREATE UNIQUE INDEX uq_inventory_moves_source
          ON inventory_stock_moves (org_id, source_module, source_event_id)
          WHERE source_event_id IS NOT NULL;

        CREATE TABLE inventory_assets (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          asset_no varchar(30) NOT NULL,
          name varchar(200) NOT NULL CHECK (btrim(name) <> ''),
          asset_class varchar(40) NOT NULL,
          project_id uuid NOT NULL,
          store_id uuid REFERENCES inventory_stores (id),
          custodian varchar(120),
          purchase_date date NOT NULL,
          cost_paise bigint NOT NULL CHECK (cost_paise > 0),
          vendor_name varchar(200),
          serial_no varchar(80),
          hsn_code varchar(8),
          warranty_till date,
          method varchar(3) CHECK (method IN ('SLM', 'WDV')),
          life_years integer CHECK (life_years BETWEEN 1 AND 60),
          status varchar(16) NOT NULL DEFAULT 'in_use'
            CHECK (status IN ('in_use', 'idle', 'under_repair', 'disposed')),
          disposed_on date,
          sale_value_paise bigint CHECK (sale_value_paise >= 0),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_inventory_asset_no UNIQUE (org_id, asset_no),
          CONSTRAINT ck_inventory_asset_disposed CHECK (
            (status = 'disposed') = (disposed_on IS NOT NULL))
        );
        CREATE UNIQUE INDEX uq_inventory_asset_serial
          ON inventory_assets (org_id, lower(serial_no)) WHERE serial_no IS NOT NULL;

        CREATE TABLE inventory_asset_events (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          asset_id uuid NOT NULL REFERENCES inventory_assets (id),
          kind varchar(16) NOT NULL
            CHECK (kind IN ('added', 'transferred', 'status', 'disposed')),
          details jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE inventory_reusable_lots (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          lot_no varchar(30) NOT NULL,
          name varchar(200) NOT NULL CHECK (btrim(name) <> ''),
          uom varchar(16) NOT NULL,
          qty numeric(18, 3) NOT NULL CHECK (qty >= 0),
          unit_cost_paise bigint NOT NULL CHECK (unit_cost_paise > 0),
          max_uses integer NOT NULL CHECK (max_uses > 0),
          uses integer NOT NULL DEFAULT 0 CHECK (uses >= 0),
          project_id uuid NOT NULL,
          store_id uuid REFERENCES inventory_stores (id),
          status varchar(20) NOT NULL DEFAULT 'in_use'
            CHECK (status IN ('in_use', 'idle', 'fully_amortised')),
          hsn_code varchar(8),
          vendor_name varchar(200),
          purchase_date date NOT NULL,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_inventory_lot_no UNIQUE (org_id, lot_no)
        );

        CREATE TABLE inventory_reusable_events (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          lot_id uuid NOT NULL REFERENCES inventory_reusable_lots (id),
          kind varchar(16) NOT NULL CHECK (kind IN ('added', 'cycle', 'transferred_out',
            'transferred_in', 'status')),
          qty numeric(18, 3),
          cycles integer,
          amount_paise bigint,
          details jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    for table in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION app_forbid_change();"
        )
    for table in MUTABLE + APPEND_ONLY:
        policies = {
            f"{table}_tenant_select": ("SELECT", TENANT),
            f"{table}_tenant_insert": ("INSERT", TENANT),
        }
        privileges = ["SELECT", "INSERT"]
        if table in MUTABLE:
            policies[f"{table}_tenant_update"] = ("UPDATE", TENANT)
            privileges.append("UPDATE")
        op.execute(enable_rls(table, policies))
        op.execute(grant_app(table, privileges))


def downgrade() -> None:
    op.execute(
        "DROP TABLE inventory_reusable_events, inventory_reusable_lots, inventory_asset_events,"
        " inventory_assets, inventory_stock_moves, inventory_stock_items, inventory_stores"
    )
