"""bulk_orders: bulk orders (multi-site rate contracts), site allocations and call-offs

Source: the reference prototype's "Bulk Orders & Site Call-offs" screen (`p-bulk`,
`Calc.bulkStats`, `Calc.release`), role-screen-access.md (rows "Bulk Orders & Call-offs",
"Create a bulk order", "Allocate a bulk order", "Release a call-off"), business rules
BR-007 (a site with bulk allocations or call-offs cannot be removed) and BR-407 (call-offs
cannot exceed the ordered or allocated quantity).

- bulk_orders: one material, one vendor, a total quantity at a volume rate, valid till a
  date; the call-off notice and minimum call-off; the order approval request when its value
  is above the company's bulk approval limit; the balance closed by Procurement.
- bulk_allocations: the quantity assigned to a site of a project (Procurement assigns).
- bulk_call_offs: a site's call-off of part of its allocation. Each one becomes a purchase
  order at the bulk rate (Purchase Orders, through the `bulk_orders.call_off_released`
  event); the order's number is kept here when it is issued.
- Forced RLS on org_id everywhere.

Revision ID: bo_0001
Revises:
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "bo_0001"
down_revision = None
branch_labels = ("bulk_orders",)
depends_on = ("org_0001", "core_0001")

STATUS = "('pending_approval', 'active', 'rejected', 'closed')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE bulk_orders (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(20) NOT NULL,
          item_id uuid NOT NULL,
          item_code varchar(40) NOT NULL,
          description varchar(500) NOT NULL,
          uom varchar(16) NOT NULL,
          reference_project_id uuid,
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          quantity numeric(14, 3) NOT NULL CHECK (quantity > 0),
          rate_paise bigint NOT NULL CHECK (rate_paise > 0),
          reference_rate_paise bigint CHECK (reference_rate_paise > 0),
          gst_bp integer NOT NULL CHECK (gst_bp BETWEEN 0 AND 2800),
          freight_per_unit_paise bigint NOT NULL DEFAULT 0 CHECK (freight_per_unit_paise >= 0),
          advance_bp integer NOT NULL DEFAULT 0 CHECK (advance_bp BETWEEN 0 AND 10000),
          credit_days integer NOT NULL DEFAULT 0 CHECK (credit_days BETWEEN 0 AND 365),
          valid_till date NOT NULL,
          call_off_notice_days integer NOT NULL DEFAULT 0
            CHECK (call_off_notice_days BETWEEN 0 AND 365),
          min_call_off_qty numeric(14, 3) NOT NULL DEFAULT 1 CHECK (min_call_off_qty > 0),
          terms varchar(4000),
          status varchar(20) NOT NULL CHECK (status IN {STATUS}),
          approval_request_id uuid,
          approved_at timestamptz,
          closed_qty numeric(14, 3) NOT NULL DEFAULT 0 CHECK (closed_qty >= 0),
          close_reason varchar(500),
          closed_by uuid,
          closed_at timestamptz,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_bulk_orders_no UNIQUE (org_id, number),
          CONSTRAINT ck_bulk_orders_closed CHECK (closed_qty <= quantity)
        );
        CREATE INDEX ix_bulk_orders_status ON bulk_orders (org_id, status);

        CREATE TABLE bulk_allocations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          bulk_order_id uuid NOT NULL REFERENCES bulk_orders (id),
          project_id uuid NOT NULL,
          store_id uuid,
          site_name varchar(200) NOT NULL,
          project_line_id uuid,
          quantity numeric(14, 3) NOT NULL CHECK (quantity >= 0),
          updated_by uuid NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_bulk_allocations_site UNIQUE (bulk_order_id, project_id, site_name)
        );
        CREATE INDEX ix_bulk_allocations_site ON bulk_allocations (org_id, project_id, store_id);

        CREATE TABLE bulk_call_offs (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          number varchar(20) NOT NULL,
          bulk_order_id uuid NOT NULL REFERENCES bulk_orders (id),
          allocation_id uuid NOT NULL REFERENCES bulk_allocations (id),
          project_id uuid NOT NULL,
          quantity numeric(14, 3) NOT NULL CHECK (quantity > 0),
          required_by date NOT NULL,
          department_id uuid,
          remarks varchar(1000),
          value_paise bigint NOT NULL CHECK (value_paise >= 0),
          gst_paise bigint NOT NULL CHECK (gst_paise >= 0),
          released_by uuid NOT NULL,
          released_at timestamptz NOT NULL DEFAULT now(),
          po_id uuid,
          po_number varchar(40),
          CONSTRAINT uq_bulk_call_offs_no UNIQUE (org_id, number)
        );
        CREATE INDEX ix_bulk_call_offs_order ON bulk_call_offs (bulk_order_id);
        """
    )
    for table, privileges in (
        ("bulk_orders", ["SELECT", "INSERT", "UPDATE"]),
        ("bulk_allocations", ["SELECT", "INSERT", "UPDATE", "DELETE"]),
        ("bulk_call_offs", ["SELECT", "INSERT", "UPDATE"]),
    ):
        policies = {
            f"{table}_tenant_select": ("SELECT", TENANT),
            f"{table}_tenant_insert": ("INSERT", TENANT),
            f"{table}_tenant_update": ("UPDATE", TENANT),
        }
        if "DELETE" in privileges:
            policies[f"{table}_tenant_delete"] = ("DELETE", TENANT)
        op.execute(enable_rls(table, policies))
        op.execute(grant_app(table, privileges))


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before bo_0001")
