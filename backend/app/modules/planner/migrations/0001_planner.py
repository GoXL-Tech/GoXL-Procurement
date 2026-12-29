"""planner: the procurement plan a project is worked to (screen 6)

What the screen needs, per material on a project: how much, the day it is needed on site,
and how long the vendor takes. From those three the release-RFQ-by date follows, and from
that the overdue count, the delay at risk and the liquidated-damage exposure (BR-207).

**Where the three come from, honestly.**

- *Quantity* and the material itself are Material Master's project lines; the plan copies
  the description and unit at the moment the row is added, as a purchase order copies the
  terms it was raised on, so a later edit upstream does not rewrite a plan somebody
  worked to.
- *Needed on site* has no source in this system. **BRG-C2 is unanswered** - nobody has
  said whether it comes from the BOQ, the project schedule or a person - so it is typed
  in, and the row records who typed it.
- *Lead time* is the vendor's. The founder answered **BRG-C1** on 11 Dec 2026: the vendor
  fills it in, and later the system predicts one from history. A vendor cannot fill
  anything today - it quotes `delivery_days` only when an RFQ already exists, which is
  after the moment this screen is for - so it is typed in as well, and
  `lead_time_source` records whether a person or a vendor gave it. When vendors can
  supply one, rows start arriving with `vendor` and nothing else here changes.

A plan row is **one material on one project**. Staged deliveries of the same material are
a real thing and are deliberately not modelled as two rows: that would double every count
on the screen. If the company needs them, that is a change here, not a workaround.

`procurement_plan_nudges` is the Notification log tab: who was told, when, and what they
were told, so the same row is not nudged twice by accident and so a person can see what
engineering was actually sent.

Revision ID: pln_0001
Revises:
Create Date: 2026-12-29
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pln_0001"
down_revision = None
branch_labels = ("planner",)
depends_on = ("org_0001", "prj_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE procurement_plan_items (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),

          -- Material Master's project line and item. No foreign key: Material Master is a
          -- module a company buys separately, and this module may not reach into its
          -- tables. The description and unit are copied at the moment the row is added.
          project_line_id uuid NOT NULL,
          item_id uuid NOT NULL,
          item_code varchar(64) NOT NULL,
          description varchar(300) NOT NULL,
          uom varchar(16) NOT NULL,

          quantity numeric(18, 3) NOT NULL
            CONSTRAINT ck_plan_quantity CHECK (quantity > 0),
          needed_on_site date NOT NULL,
          lead_time_days integer NOT NULL
            CONSTRAINT ck_plan_lead_time CHECK (lead_time_days >= 0),
          lead_time_source varchar(8) NOT NULL DEFAULT 'entered'
            CONSTRAINT ck_plan_lead_source CHECK (lead_time_source IN ('entered', 'vendor')),
          note varchar(500),

          added_by uuid NOT NULL,
          added_at timestamptz NOT NULL DEFAULT now(),
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now(),

          CONSTRAINT uq_plan_line UNIQUE (project_id, project_line_id)
        );

        CREATE INDEX ix_plan_project ON procurement_plan_items (org_id, project_id);

        CREATE TABLE procurement_plan_nudges (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          plan_item_id uuid NOT NULL
            REFERENCES procurement_plan_items (id) ON DELETE CASCADE,
          -- What engineering was actually told, kept as it was sent.
          message varchar(1000) NOT NULL,
          recipients integer NOT NULL
            CONSTRAINT ck_plan_nudge_recipients CHECK (recipients >= 0),
          sent_by uuid NOT NULL,
          sent_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_plan_nudge_item ON procurement_plan_nudges (plan_item_id, sent_at DESC);
        """
    )
    op.execute(
        enable_rls("procurement_plan_items", {"procurement_plan_items_tenant": ("ALL", TENANT)})
    )
    op.execute(
        enable_rls("procurement_plan_nudges", {"procurement_plan_nudges_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("procurement_plan_items", ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    # A nudge is a record of something that was sent: it is never edited or withdrawn.
    op.execute(grant_app("procurement_plan_nudges", ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute("DROP TABLE procurement_plan_nudges, procurement_plan_items;")
