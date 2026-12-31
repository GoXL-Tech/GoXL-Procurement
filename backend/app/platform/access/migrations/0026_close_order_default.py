"""access: who may close a purchase order (founder answer PO-2, 11 Dec 2026)

The Project Manager in a service business, the Procurement Manager in a materials or
manufacturing one. Both roles get the permission; the Purchase Orders module checks which of
the two it is in this company. The Super Admin needs no row (ADR-0016).

Revision ID: acc_0026
Revises: acc_0025
Create Date: 2026-12-30
"""

from alembic import op

revision = "acc_0026"
down_revision = "acc_0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source) VALUES"
        " ('project_manager', 'purchase_orders.close', 'founder PO-2, 11 Dec 2026'),"
        " ('procurement_manager', 'purchase_orders.close', 'founder PO-2, 11 Dec 2026')"
        " ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_default_permissions WHERE permission_id = 'purchase_orders.close';"
    )
