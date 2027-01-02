"""service orders: the company records that the contractor accepted, outside the portal

Many contractors say yes on the telephone or by e-mail and never open the Vendor Portal.
Until the order was accepted its work could not be received at site, so the company may now
write the acceptance down for the contractor, as it already can for a purchase order.

- `acknowledged_for_vendor`: true when the company recorded the acceptance;
- `acknowledged_note`: how the contractor said yes ("confirmed on the phone by ..."), for the
  company only.

Revision ID: so_0007
Revises: so_0006
Create Date: 2027-01-02
"""

from alembic import op

revision = "so_0007"
down_revision = "so_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE service_orders
          ADD COLUMN acknowledged_for_vendor boolean NOT NULL DEFAULT false,
          ADD COLUMN acknowledged_note varchar(500);
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE service_orders DROP COLUMN acknowledged_for_vendor,"
        " DROP COLUMN acknowledged_note"
    )
