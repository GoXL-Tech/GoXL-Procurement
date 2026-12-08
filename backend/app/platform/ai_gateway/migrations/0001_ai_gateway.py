"""ai_gateway: what was asked of a model, and what it said

Two tables, and the split between them is the point.

- `ai_requests` is the provenance record (R-301): the capability and version asked for, the
  provider, model and prompt version that answered, whether the result was simulated, who
  asked, which documents went in, how long it took and what it cost. One row per ask, kept
  whether the ask succeeded or failed.
- `ai_results` is what the model said, after the gateway validated it against the
  capability's schema: the output, a confidence per field and a source reference per field.

**Nothing here is a decision or an authoritative figure.** A human review — accepted,
corrected or rejected, and by whom — is recorded by the *consuming* module on its own
record, against its own business object. The gateway keeps only what the model said, so
that months later the two can be compared: this is what it suggested, that is what a person
decided. Mixing them into one row would lose that.

Both tables are append-only for the application role: it may INSERT and SELECT, and the
only UPDATE it may make is to a request's outcome columns (status, latency, cost, note),
which the gateway sets once when the provider answers. Nothing can rewrite what a model
said after the fact.

Revision ID: aig_0001
Revises:
Create Date: 2026-12-08
"""

from alembic import op

from app.core.sql import APP_ROLE, TENANT, enable_rls, grant_app

revision = "aig_0001"
down_revision = None
branch_labels = ("ai_gateway",)
depends_on = ("core_0001", "org_0001")

STATUSES = "('queued', 'done', 'failed')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE ai_requests (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          capability varchar(80) NOT NULL,
          -- the entitlement capability of the module that asked, checked again before the
          -- provider is called
          requires varchar(80) NOT NULL,
          provider varchar(40) NOT NULL,
          model varchar(80) NOT NULL,
          prompt_version varchar(20) NOT NULL,
          simulated boolean NOT NULL,
          document_ids uuid[] NOT NULL DEFAULT '{{}}',
          inputs jsonb NOT NULL DEFAULT '{{}}'::jsonb,
          status varchar(16) NOT NULL DEFAULT 'queued'
            CONSTRAINT ck_ai_requests_status CHECK (status IN {STATUSES}),
          -- why a request produced nothing: no provider, a refusal, a schema failure
          note varchar(2000) NOT NULL DEFAULT '',
          requested_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          answered_at timestamptz,
          latency_ms integer
            CONSTRAINT ck_ai_requests_latency CHECK (latency_ms IS NULL OR latency_ms >= 0),
          -- millionths of a rupee, so a fraction of a paise is still countable
          cost_micro bigint NOT NULL DEFAULT 0
            CONSTRAINT ck_ai_requests_cost CHECK (cost_micro >= 0),
          CONSTRAINT ck_ai_requests_answered
            CHECK ((status = 'queued') = (answered_at IS NULL))
        );
        CREATE INDEX ix_ai_requests_org ON ai_requests (org_id, created_at DESC);
        CREATE INDEX ix_ai_requests_queued ON ai_requests (id) WHERE status = 'queued';

        CREATE TABLE ai_results (
          request_id uuid PRIMARY KEY REFERENCES ai_requests (id) ON DELETE CASCADE,
          org_id uuid NOT NULL REFERENCES organisations (id),
          -- validated against the capability's output model before it was written
          output jsonb NOT NULL,
          confidences jsonb NOT NULL DEFAULT '{{}}'::jsonb,
          sources jsonb NOT NULL DEFAULT '{{}}'::jsonb,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        enable_rls(
            "ai_requests",
            {
                "ai_requests_tenant_select": ("SELECT", TENANT),
                "ai_requests_tenant_insert": ("INSERT", TENANT),
                "ai_requests_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(
        enable_rls(
            "ai_results",
            {
                "ai_results_tenant_select": ("SELECT", TENANT),
                "ai_results_tenant_insert": ("INSERT", TENANT),
            },
        )
    )
    op.execute(grant_app("ai_requests", ["SELECT", "INSERT"]))
    # The outcome of a request is written once, when the provider answers. Everything else
    # about the ask - capability, provider, who asked, which documents - is immutable.
    op.execute(
        "GRANT UPDATE (status, note, answered_at, latency_ms, cost_micro)"
        f" ON ai_requests TO {APP_ROLE};"
    )
    op.execute(grant_app("ai_results", ["SELECT", "INSERT"]))
    op.execute(
        """
        CREATE TRIGGER ai_results_append_only
          BEFORE UPDATE OR DELETE ON ai_results
          FOR EACH STATEMENT EXECUTE FUNCTION app_forbid_change();
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE ai_results, ai_requests")
