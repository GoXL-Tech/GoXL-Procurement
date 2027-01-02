"""purchase_orders: the next number follows the highest one in use

It was one more than how many there are, which is only right while no number is missing. A
company that carries on from its earlier numbers, or removes a record, would have been given
a number it had already used.

Revision ID: po_0006
Revises: po_0005
Create Date: 2026-12-31
"""

from alembic import op

revision = "po_0006"
down_revision = "po_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION po_next_number(p_org uuid, p_year integer)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE n integer; prefix text;
        BEGIN
          prefix := 'PO-' || p_year::text;
          PERFORM pg_advisory_xact_lock(hashtext('po:' || p_org::text));
          SELECT coalesce(max(substring(number FROM '[0-9]+$')::integer), 0) + 1 INTO n FROM purchase_orders
            WHERE org_id = p_org AND number LIKE prefix || '-%';
          RETURN prefix || '-' || lpad(n::text, 4, '0');
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION po_next_number(p_org uuid, p_year integer)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE n integer; prefix text;
        BEGIN
          prefix := 'PO-' || p_year::text;
          PERFORM pg_advisory_xact_lock(hashtext('po:' || p_org::text));
          SELECT count(*) + 1 INTO n FROM purchase_orders
            WHERE org_id = p_org AND number LIKE prefix || '-%';
          RETURN prefix || '-' || lpad(n::text, 4, '0');
        END $$;
        """
    )
