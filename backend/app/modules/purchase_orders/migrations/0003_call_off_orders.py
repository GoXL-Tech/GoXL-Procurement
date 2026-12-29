"""purchase_orders: an order can also come from a bulk-order call-off

Until now every purchase order came from one place: an award, approved on the `order`
ladder (BR-401). Bulk Orders & Site Call-offs (built 10 Dec) is the second: a site calls
off part of a bulk order already placed and already approved, and the order that goes to
the vendor carries the bulk rate. `bulk_orders` publishes `call_off_released` with
everything needed and waits for the order; until this, a call-off showed "PO not issued
yet" for ever.

So the four columns that tie an order to its award become **nullable**, and a check keeps
every row honest: an order carries *either* the whole award chain *or* a call-off, never
both and never neither. `call_off_id` is unique, which is what makes a repeated delivery
of the event raise nothing new - the same guarantee `uq_po_award` gives the award side.

`source_reference` is the one thing copied across the boundary: the call-off and bulk
order numbers as a line of text ("CO-2026-0007 against BPO-2026-0003"), so a printed
order can name where it came from without this module reading another module's tables.
The award side leaves it null; its chain is already readable through `rfq_id`.

Revision ID: po_0003
Revises: po_0002
Create Date: 2026-12-26
"""

from alembic import op

revision = "po_0003"
down_revision = "po_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE purchase_orders
          ALTER COLUMN rfq_id DROP NOT NULL,
          ALTER COLUMN quotation_id DROP NOT NULL,
          ALTER COLUMN award_id DROP NOT NULL,
          ALTER COLUMN approval_id DROP NOT NULL,
          ADD COLUMN call_off_id uuid,
          ADD COLUMN source_reference varchar(200);

        ALTER TABLE purchase_orders
          ADD CONSTRAINT uq_po_call_off UNIQUE (call_off_id);

        ALTER TABLE purchase_orders
          ADD CONSTRAINT ck_po_source CHECK (
            (
              rfq_id IS NOT NULL AND quotation_id IS NOT NULL
              AND award_id IS NOT NULL AND approval_id IS NOT NULL
              AND call_off_id IS NULL
            ) OR (
              call_off_id IS NOT NULL
              AND rfq_id IS NULL AND quotation_id IS NULL
              AND award_id IS NULL AND approval_id IS NULL
            )
          );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM purchase_order_lines WHERE po_id IN
          (SELECT id FROM purchase_orders WHERE call_off_id IS NOT NULL);
        DELETE FROM purchase_orders WHERE call_off_id IS NOT NULL;
        ALTER TABLE purchase_orders
          DROP CONSTRAINT ck_po_source,
          DROP CONSTRAINT uq_po_call_off,
          DROP COLUMN source_reference,
          DROP COLUMN call_off_id,
          ALTER COLUMN rfq_id SET NOT NULL,
          ALTER COLUMN quotation_id SET NOT NULL,
          ALTER COLUMN award_id SET NOT NULL,
          ALTER COLUMN approval_id SET NOT NULL;
        """
    )
