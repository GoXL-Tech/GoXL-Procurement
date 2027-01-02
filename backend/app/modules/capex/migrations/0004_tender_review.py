"""capex: the kinds of tender document, and what the AI says about a condition

`comment` and `action` are why a condition matters for buying and what to do about it. The AI
suggests them with the wording; a person accepts, changes or rejects the whole suggestion.
`simulated` marks a suggestion that no AI made, so that a screen can say so.

Revision ID: cpx_0004
Revises: cpx_0003
Create Date: 2027-01-02
"""

from alembic import op

revision = "cpx_0004"
down_revision = "cpx_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE capex_tender_documents
          DROP CONSTRAINT ck_capex_tender_docs_purpose,
          ADD CONSTRAINT ck_capex_tender_docs_purpose CHECK (purpose IN
            ('tender', 'boq', 'other', 'notice', 'commercial', 'technical', 'drawings',
             'addendum', 'vendor_list', 'approval'));
        ALTER TABLE capex_tender_conditions
          ADD COLUMN comment varchar(2000) NOT NULL DEFAULT '',
          ADD COLUMN action varchar(2000) NOT NULL DEFAULT '',
          ADD COLUMN simulated boolean NOT NULL DEFAULT false
            CONSTRAINT ck_capex_tender_conditions_simulated CHECK (source = 'ai' OR NOT simulated);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE capex_tender_conditions
          DROP COLUMN comment, DROP COLUMN action, DROP COLUMN simulated;
        UPDATE capex_tender_documents SET purpose = 'other'
          WHERE purpose NOT IN ('tender', 'boq', 'other');
        ALTER TABLE capex_tender_documents
          DROP CONSTRAINT ck_capex_tender_docs_purpose,
          ADD CONSTRAINT ck_capex_tender_docs_purpose
            CHECK (purpose IN ('tender', 'boq', 'other'));
        """
    )
