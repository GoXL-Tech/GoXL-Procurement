"""organisations: public SQL interface organisation_public_info(id)

Other modules' database functions must not read the organisations table directly
(ADR-0013). This function is the published interface: kind and status only.

Revision ID: org_0002
Revises: org_0001
Create Date: 2026-11-22
"""

from alembic import op

revision = "org_0002"
down_revision = "org_0001"
branch_labels = None
depends_on = None

SIGNATURE = "organisation_public_info(uuid)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION organisation_public_info(p_id uuid)
        RETURNS TABLE (kind text, status text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT kind::text, status::text FROM organisations WHERE id = p_id
        $$;
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO goxl_app;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SIGNATURE}")
