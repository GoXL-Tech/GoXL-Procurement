"""organisations: the two rules the setup screen has that the back end did not

- **Stock guard "off".** The reference offers off / warn / block (screen 3). Only warn and
  block were stored, and NULL meant "not chosen yet", so a company could not actually turn
  the guard off. `off` is now a value of its own and NULL keeps its old meaning.
- **The CAPEX justification rule.** "A requisition above the department's CAPEX allocation
  needs a written reason" is one of the preset rules (approval-matrix §3). Nothing stored
  it. Default false: a rule nobody has turned on does not apply.

Revision ID: org_0006
Revises: org_0005
Create Date: 2026-12-04
"""

from alembic import op

revision = "org_0006"
down_revision = "org_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE organisation_settings
          DROP CONSTRAINT organisation_settings_stock_guard_check;
        ALTER TABLE organisation_settings
          ADD CONSTRAINT organisation_settings_stock_guard_check
          CHECK (stock_guard IN ('off', 'warn', 'block'));
        ALTER TABLE organisation_settings
          ADD COLUMN capex_justification_required boolean NOT NULL DEFAULT false;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE organisation_settings SET stock_guard = NULL WHERE stock_guard = 'off';
        ALTER TABLE organisation_settings DROP COLUMN capex_justification_required;
        ALTER TABLE organisation_settings
          DROP CONSTRAINT organisation_settings_stock_guard_check;
        ALTER TABLE organisation_settings
          ADD CONSTRAINT organisation_settings_stock_guard_check
          CHECK (stock_guard IN ('warn', 'block'));
        """
    )
