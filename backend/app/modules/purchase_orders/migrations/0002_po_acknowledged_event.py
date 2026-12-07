"""purchase_orders: the vendor's acknowledgement now reaches the buyer's event stream

BR-402 has two halves. The first was built with the module: the vendor confirms, the
acknowledgement is stored with its timestamp and the company's "awaiting acknowledgement"
count falls. The second — *the buyer is notified* — could not be built, because
`purchase_order_acknowledge` runs in a vendor's tenant and neither the outbox nor the
Notification Center accepts a write for another organisation from there.

Core migration 0003 added `outbox_publish_on_behalf`, callable only from inside a
`SECURITY DEFINER` function like this one. So the acknowledgement now publishes
`purchase_orders.po_acknowledged` into the **buying company's** stream, in the same
transaction as the status change, and this module's own relay handler — which the relay
runs in the buyer's context — writes the notice. The vendor session never touches the
buyer's notifications table.

The publish sits inside the same `UPDATE ... RETURNING` guard, so an acknowledgement that
changed nothing (already acknowledged, cancelled, not this vendor's order) publishes
nothing and the handler cannot be woken twice for one confirmation.

Revision ID: po_0002
Revises: po_0001
Create Date: 2026-12-07
"""

from alembic import op

revision = "po_0002"
down_revision = "po_0001"
branch_labels = None
depends_on = ("core_0003",)

KIND = "coalesce(current_setting('app.org_kind', true), '')"

BODY = """
        CREATE OR REPLACE FUNCTION purchase_order_acknowledge(p_po uuid, p_user uuid)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE moved uuid; owner_org uuid; po_number text;
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          UPDATE purchase_orders
             SET status = 'acknowledged', acknowledged_at = now(),
                 acknowledged_by = p_user, updated_at = now()
           WHERE id = p_po AND vendor_org_id = app_current_org() AND status = 'issued'
          RETURNING id, org_id, number INTO moved, owner_org, po_number;
          IF moved IS NULL THEN
            RETURN false;
          END IF;
          {PUBLISH}
          RETURN true;
        END $$;
"""

PUBLISH = """PERFORM outbox_publish_on_behalf(
            owner_org, 'purchase_orders', 'purchase_orders.po_acknowledged', 1,
            jsonb_build_object(
              'po_id', moved, 'number', po_number,
              'vendor_org_id', app_current_org(), 'acknowledged_by', p_user));"""


def upgrade() -> None:
    op.execute(BODY.format(KIND=KIND, PUBLISH=PUBLISH))


def downgrade() -> None:
    op.execute(BODY.format(KIND=KIND, PUBLISH=""))
