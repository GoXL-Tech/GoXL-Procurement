"""workflow: the approval engine (rules, requests, steps, history)

- approval_policies: one ladder (requisition, order, payment) for the company or for one
  project, versioned. A change creates a new version; the old one is switched off and
  kept, so every request can show the exact rule it used. Only `active` may change.
- approval_policy_bands: the amount bands of a policy version (up to 8, limits rising,
  last band open), each with its chain of roles in order. Never changed.
- approval_requests: one request for approval of one business record (owned by another
  module). At most one open request per record.
- approval_steps: the chain of a request, per round (a resubmission starts a new round).
- approval_actions: append-only history of everything that happened to a request.
- Forced RLS on org_id everywhere: a company sees only its own approvals.

Revision ID: wf_0001
Revises:
Create Date: 2026-11-30
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "wf_0001"
down_revision = None
branch_labels = ("workflow",)
depends_on = ("org_0001", "core_0001")

LADDERS = "('requisition', 'order', 'payment')"
REQUEST_STATUSES = "('pending', 'clarification', 'approved', 'rejected', 'withdrawn')"
STEP_STATUSES = "('waiting', 'pending', 'approved', 'rejected', 'clarify', 'skipped', 'cancelled')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE approval_policies (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          ladder varchar(16) NOT NULL CHECK (ladder IN {LADDERS}),
          project_id uuid,
          version integer NOT NULL CHECK (version > 0),
          preset varchar(32),
          same_person_many_steps boolean NOT NULL DEFAULT false,
          active boolean NOT NULL DEFAULT true,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_approval_policies_version
            UNIQUE NULLS NOT DISTINCT (org_id, ladder, project_id, version)
        );
        CREATE UNIQUE INDEX uq_approval_policies_active
          ON approval_policies (org_id, ladder, project_id) NULLS NOT DISTINCT WHERE active;

        CREATE FUNCTION approval_policies_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF (NEW.id, NEW.org_id, NEW.ladder, NEW.project_id, NEW.version, NEW.preset,
              NEW.same_person_many_steps, NEW.created_by, NEW.created_at)
             IS DISTINCT FROM
             (OLD.id, OLD.org_id, OLD.ladder, OLD.project_id, OLD.version, OLD.preset,
              OLD.same_person_many_steps, OLD.created_by, OLD.created_at)
             OR (NEW.active AND NOT OLD.active) THEN
            RAISE EXCEPTION 'approval rules are versioned: create a new version instead';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER approval_policies_guard BEFORE UPDATE ON approval_policies
          FOR EACH ROW EXECUTE FUNCTION approval_policies_guard();

        CREATE TABLE approval_policy_bands (
          policy_id uuid NOT NULL REFERENCES approval_policies (id),
          org_id uuid NOT NULL REFERENCES organisations (id),
          band_no smallint NOT NULL CHECK (band_no BETWEEN 1 AND 8),
          up_to_paise bigint CHECK (up_to_paise > 0),
          steps text[] NOT NULL CHECK (cardinality(steps) BETWEEN 1 AND 12),
          PRIMARY KEY (policy_id, band_no)
        );
        CREATE TRIGGER approval_policy_bands_append_only
          BEFORE UPDATE OR DELETE ON approval_policy_bands
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();

        CREATE TABLE approval_requests (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          ladder varchar(16) NOT NULL CHECK (ladder IN {LADDERS}),
          owner_module varchar(64) NOT NULL,
          subject_type varchar(64) NOT NULL,
          subject_id varchar(64) NOT NULL,
          title varchar(200),
          amount_paise bigint NOT NULL CHECK (amount_paise >= 0),
          project_id uuid,
          raised_by uuid NOT NULL,
          policy_id uuid NOT NULL REFERENCES approval_policies (id),
          round integer NOT NULL DEFAULT 1 CHECK (round > 0),
          status varchar(16) NOT NULL DEFAULT 'pending' CHECK (status IN {REQUEST_STATUSES}),
          current_step smallint,
          hold_reason varchar(500),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          decided_at timestamptz
        );
        CREATE UNIQUE INDEX uq_approval_requests_open
          ON approval_requests (org_id, owner_module, subject_type, subject_id)
          WHERE status IN ('pending', 'clarification');
        CREATE INDEX ix_approval_requests_status ON approval_requests (org_id, status, ladder);
        CREATE INDEX ix_approval_requests_raiser ON approval_requests (org_id, raised_by);

        CREATE TABLE approval_steps (
          id bigserial PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          request_id uuid NOT NULL REFERENCES approval_requests (id),
          round integer NOT NULL,
          step_no smallint NOT NULL CHECK (step_no > 0),
          role varchar(40) NOT NULL,
          project_scoped boolean NOT NULL,
          status varchar(16) NOT NULL CHECK (status IN {STEP_STATUSES}),
          skip_reason varchar(64),
          acted_by uuid,
          acted_at timestamptz,
          comment varchar(1000),
          as_super_admin boolean NOT NULL DEFAULT false,
          CONSTRAINT uq_approval_steps UNIQUE (request_id, round, step_no)
        );
        CREATE INDEX ix_approval_steps_pending ON approval_steps (org_id, status, role);

        CREATE TABLE approval_actions (
          id bigserial PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          request_id uuid NOT NULL REFERENCES approval_requests (id),
          round integer NOT NULL,
          step_no smallint,
          action varchar(32) NOT NULL,
          actor uuid,
          comment varchar(1000),
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_approval_actions_request ON approval_actions (request_id, id);
        CREATE TRIGGER approval_actions_append_only
          BEFORE UPDATE OR DELETE ON approval_actions
          FOR EACH ROW EXECUTE FUNCTION app_forbid_change();
        """
    )
    for table, privileges in (
        ("approval_policies", ["SELECT", "INSERT", "UPDATE"]),
        ("approval_policy_bands", ["SELECT", "INSERT"]),
        ("approval_requests", ["SELECT", "INSERT", "UPDATE"]),
        ("approval_steps", ["SELECT", "INSERT", "UPDATE"]),
        ("approval_actions", ["SELECT", "INSERT"]),
    ):
        policies = {f"{table}_tenant_select": ("SELECT", TENANT)}
        policies[f"{table}_tenant_insert"] = ("INSERT", TENANT)
        if "UPDATE" in privileges:
            policies[f"{table}_tenant_update"] = ("UPDATE", TENANT)
        op.execute(enable_rls(table, policies))
        op.execute(grant_app(table, privileges))
    op.execute("GRANT USAGE ON SEQUENCE approval_steps_id_seq TO goxl_app;")
    op.execute("GRANT USAGE ON SEQUENCE approval_actions_id_seq TO goxl_app;")
    op.execute("REVOKE ALL ON FUNCTION approval_policies_guard() FROM PUBLIC;")


def downgrade() -> None:
    op.execute(
        "DROP TABLE approval_actions, approval_steps, approval_requests,"
        " approval_policy_bands, approval_policies;"
        " DROP FUNCTION approval_policies_guard();"
    )
