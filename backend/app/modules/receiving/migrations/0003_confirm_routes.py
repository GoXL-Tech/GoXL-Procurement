"""receiving: who confirms a receipt, chosen per project (founder, R-1, 10 Dec 2026)

- receiving_confirm_routes: one row per project once its Project Manager (or the Super
  Admin) has chosen: `department_head` - the head of the receipt's department confirms
  it (the prototype routes confirmation to the in-charge of the requisition's
  department); `any_confirmer` - anyone with the confirm right on the project (what the
  system did so far). No row = `any_confirmer`.
- department_id on material GRNs, service GRNs and site purchases: the project department
  the receipt is for, picked when it is recorded (needed when the project routes to the
  department head).

Revision ID: rcv_0003
Revises: rcv_0002
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "rcv_0003"
down_revision = "rcv_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE receiving_confirm_routes (
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL,
          mode varchar(20) NOT NULL CHECK (mode IN ('department_head', 'any_confirmer')),
          set_by uuid NOT NULL,
          set_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (org_id, project_id)
        );
        ALTER TABLE receiving_grns ADD COLUMN department_id uuid;
        ALTER TABLE receiving_service_grns ADD COLUMN department_id uuid;
        ALTER TABLE receiving_site_purchases ADD COLUMN department_id uuid;
        """
    )
    op.execute(
        enable_rls(
            "receiving_confirm_routes",
            {
                "receiving_confirm_routes_tenant_select": ("SELECT", TENANT),
                "receiving_confirm_routes_tenant_insert": ("INSERT", TENANT),
                "receiving_confirm_routes_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("receiving_confirm_routes", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute(
        "ALTER TABLE receiving_site_purchases DROP COLUMN department_id;"
        " ALTER TABLE receiving_service_grns DROP COLUMN department_id;"
        " ALTER TABLE receiving_grns DROP COLUMN department_id;"
        " DROP TABLE receiving_confirm_routes;"
    )
