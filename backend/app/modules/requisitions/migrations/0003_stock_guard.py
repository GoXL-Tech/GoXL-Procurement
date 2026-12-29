"""requisitions: the stock guard's own evidence (BR-202, BR-203)

When stock already covers what is being asked for, the founder's screen requires a
justification (JM p.22, F sec.5 st.4). Two columns hold what happened at that moment:

- `stock_on_hand` - what Inventory & Assets said was available for this project when the
  requisition was raised, in the item's own unit. It is a **reading, not a running
  figure**: stock moves afterwards, and a justification has to be read against the number
  the raiser was shown, not against today's.
- `stock_justification` - why the company is buying anyway.

Both are null for every requisition raised where the guard did not run: a company without
Inventory & Assets, a company whose guard is switched off, a service or small-store
request, or an item nobody stocks. A null therefore means *not checked*, never *no stock*.

Revision ID: req_0003
Revises: req_0002
Create Date: 2026-12-25
"""

from alembic import op

revision = "req_0003"
down_revision = "req_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE requisitions
          ADD COLUMN stock_on_hand numeric(18, 3),
          ADD COLUMN stock_justification varchar(500);
        ALTER TABLE requisitions
          ADD CONSTRAINT ck_requisitions_stock_justification
          CHECK (stock_justification IS NULL OR length(btrim(stock_justification)) >= 3);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE requisitions DROP CONSTRAINT ck_requisitions_stock_justification;
        ALTER TABLE requisitions DROP COLUMN stock_justification, DROP COLUMN stock_on_hand;
        """
    )
