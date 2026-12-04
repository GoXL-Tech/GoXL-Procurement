"""organisations: the company's org chart (registration wizard, step 3)

Step 3 of the wizard asks for the people and who reports to whom (JM p.9, screenshots
02c and 02d). The chart is drawn before anyone has an account, so a row is a **person on
paper**: a name, a designation, a system role and who they report to. `user_id` links the
row to a real account once that person is invited, and stays null until then.

Two rules the screenshots show:

- every row needs a name, or it must be removed (validation message in 02d);
- the chart is a tree. `reports_to` may not point at the row itself, and a cycle is
  refused by a trigger, so the chart can always be drawn.

Revision ID: org_0005
Revises: org_0004
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "org_0005"
down_revision = "org_0004"
branch_labels = None
depends_on = ("idn_0001", "acc_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE org_chart_entries (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          full_name varchar(200) NOT NULL
            CONSTRAINT ck_org_chart_entries_name CHECK (btrim(full_name) <> ''),
          designation varchar(100),
          role_code varchar(40) REFERENCES system_roles (code),
          reports_to uuid REFERENCES org_chart_entries (id) ON DELETE SET NULL,
          user_id uuid REFERENCES users (id) ON DELETE SET NULL,
          position integer NOT NULL DEFAULT 0,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_org_chart_entries_self CHECK (reports_to IS DISTINCT FROM id)
        );
        CREATE INDEX ix_org_chart_entries_org ON org_chart_entries (org_id, position);
        CREATE UNIQUE INDEX uq_org_chart_entries_user
          ON org_chart_entries (org_id, user_id) WHERE user_id IS NOT NULL;

        -- A chart that is not a tree cannot be drawn, so a cycle is refused outright.
        CREATE FUNCTION org_chart_no_cycle() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE step uuid := NEW.reports_to; hops integer := 0;
        BEGIN
          WHILE step IS NOT NULL LOOP
            IF step = NEW.id THEN
              RAISE EXCEPTION 'the org chart cannot report back to itself';
            END IF;
            hops := hops + 1;
            IF hops > 100 THEN
              RAISE EXCEPTION 'the org chart is nested too deeply';
            END IF;
            SELECT reports_to INTO step FROM org_chart_entries WHERE id = step;
          END LOOP;
          RETURN NEW;
        END $$;
        CREATE TRIGGER org_chart_no_cycle
          BEFORE INSERT OR UPDATE OF reports_to ON org_chart_entries
          FOR EACH ROW EXECUTE FUNCTION org_chart_no_cycle();
        """
    )
    op.execute(enable_rls("org_chart_entries", {"org_chart_entries_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("org_chart_entries", ["SELECT", "INSERT", "UPDATE", "DELETE"]))
    op.execute("REVOKE ALL ON FUNCTION org_chart_no_cycle() FROM PUBLIC;")


def downgrade() -> None:
    op.execute("DROP TABLE org_chart_entries")
    op.execute("DROP FUNCTION org_chart_no_cycle()")
