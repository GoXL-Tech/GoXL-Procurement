"""requisitions: service and works requests, and the drawings that come with them

The screen offers three kinds, not two (JM p.21): Material, **Service / work**, and Small
store items. A service requisition asks for work, and its form is its own: a work
description, an SAC code and the scope (JM p.22).

It deliberately does **not** point at Service Master. The founder's form never asks the
raiser to pick a service from a catalogue, and making Service Master a hard dependency
would force a customer who licensed materials alone to licence services too. That was open
question O-7; this answers it without taking a licensing decision. A later phase may add an
optional link to a Service Master item.

Revision ID: req_0002
Revises: req_0001
Create Date: 2026-12-04
"""

from alembic import op

revision = "req_0002"
down_revision = "req_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE requisitions DROP CONSTRAINT ck_requisitions_kind;
        ALTER TABLE requisitions ADD CONSTRAINT ck_requisitions_kind
          CHECK (kind IN ('material', 'service', 'small_store'));
        ALTER TABLE requisitions ADD COLUMN sac_code varchar(8)
          CONSTRAINT ck_requisitions_sac CHECK (sac_code IS NULL OR sac_code ~ '^[0-9]{4,8}$');
        ALTER TABLE requisitions ADD COLUMN scope text;

        -- A material or small-store request has no SAC and no scope; a service has no
        -- material and no project line. The database keeps the three kinds honest.
        ALTER TABLE requisitions ADD CONSTRAINT ck_requisitions_kind_fields CHECK (
          CASE kind
            WHEN 'service' THEN item_id IS NULL AND project_line_id IS NULL
            ELSE sac_code IS NULL AND scope IS NULL
          END
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM requisitions WHERE kind = 'service';
        ALTER TABLE requisitions DROP CONSTRAINT ck_requisitions_kind_fields;
        ALTER TABLE requisitions DROP COLUMN scope;
        ALTER TABLE requisitions DROP COLUMN sac_code;
        ALTER TABLE requisitions DROP CONSTRAINT ck_requisitions_kind;
        ALTER TABLE requisitions ADD CONSTRAINT ck_requisitions_kind
          CHECK (kind IN ('material', 'small_store'));
        """
    )
