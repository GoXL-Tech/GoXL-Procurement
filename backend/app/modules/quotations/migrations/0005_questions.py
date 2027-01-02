"""quotations: a question to a vendor about its quote, and the answer

The buyer asks before it awards: is the make the one specified, what does the deviation
mean. The quote itself stays as it was sent. The vendor is another company, so it reads and
answers through functions that show it only what was asked of it.

Revision ID: quo_0005
Revises: quo_0004
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "quo_0005"
down_revision = "quo_0004"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE quotation_questions (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          quotation_id uuid NOT NULL REFERENCES quotations (id) ON DELETE CASCADE,
          rfq_id uuid NOT NULL REFERENCES rfqs (id) ON DELETE CASCADE,
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          question varchar(1000) NOT NULL,
          asked_by uuid NOT NULL,
          asked_at timestamptz NOT NULL DEFAULT now(),
          answer varchar(2000),
          answered_at timestamptz
        );
        CREATE INDEX ix_quotation_questions_rfq ON quotation_questions (rfq_id);
        CREATE INDEX ix_quotation_questions_vendor ON quotation_questions (vendor_org_id);
        """
    )
    op.execute(enable_rls("quotation_questions", {"quotation_questions_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("quotation_questions", ["SELECT", "INSERT"]))
    op.execute(
        f"""
        CREATE FUNCTION quotation_questions_for_vendor()
        RETURNS TABLE (id uuid, rfq_id uuid, question text, asked_at timestamptz,
                       answer text, answered_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          RETURN QUERY
            SELECT q.id, q.rfq_id, q.question::text, q.asked_at, q.answer::text, q.answered_at
            FROM quotation_questions q WHERE q.vendor_org_id = app_current_org()
            ORDER BY q.asked_at;
        END $$;
        REVOKE ALL ON FUNCTION quotation_questions_for_vendor() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION quotation_questions_for_vendor() TO goxl_app;

        CREATE FUNCTION quotation_answer(p_id uuid, p_answer text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE asked quotation_questions;
        BEGIN
          IF {KIND} <> 'vendor' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'for vendors only';
          END IF;
          UPDATE quotation_questions SET answer = p_answer, answered_at = now()
            WHERE id = p_id AND vendor_org_id = app_current_org() AND answer IS NULL
            RETURNING * INTO asked;
          IF asked.id IS NULL THEN RETURN false; END IF;
          PERFORM outbox_publish_on_behalf(asked.org_id, 'quotations',
            'quotations.question_answered', 1,
            jsonb_build_object('question_id', asked.id, 'rfq_id', asked.rfq_id,
                               'asked_by', asked.asked_by));
          RETURN true;
        END $$;
        REVOKE ALL ON FUNCTION quotation_answer(uuid, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION quotation_answer(uuid, text) TO goxl_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION quotation_answer(uuid, text)")
    op.execute("DROP FUNCTION quotation_questions_for_vendor()")
    op.execute("DROP TABLE quotation_questions")
