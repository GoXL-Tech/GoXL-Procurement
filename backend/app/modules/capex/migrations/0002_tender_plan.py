"""capex: the tender documents of a project, and the review of its conditions

Screen 5, "Tender & Project Plan". Two tables, and the line between them is the line
between what a machine said and what a person decided (AI hard rule 4):

- `capex_tender_documents` registers which of the project's stored files are its tender
  pack, and whether a person has read each one. The file itself stays in `documents`;
  this table adds only what that module does not keep - the project it belongs to and
  who read it.
- `capex_tender_conditions` is the review. One row per condition, carrying the tender's
  own wording (`quoted_text`), where it came from (`source`), and what a person did with
  it (`risk`, `note`, `decision`). `ai_text` keeps the model's original wording when a
  reviewer corrects it, so the two can still be compared: the gateway keeps what was
  suggested, this table keeps what was decided, and a correction loses neither.

`risk` is **null until a person rates it**. Nothing in this system computes the risk of a
clause, and no capability returns one; a default of "medium" would be a fabricated
assessment of a penalty clause.

Revision ID: cpx_0002
Revises: cpx_0001
Create Date: 2026-12-08
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "cpx_0002"
down_revision = "cpx_0001"
branch_labels = None
# ai_requests as well: a condition records which request suggested it.
depends_on = ("org_0001", "prj_0001", "doc_0001", "aig_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE capex_tender_documents (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          document_id uuid NOT NULL REFERENCES documents (id),
          purpose varchar(16) NOT NULL
            CONSTRAINT ck_capex_tender_docs_purpose
            CHECK (purpose IN ('tender', 'boq', 'other')),
          status varchar(10) NOT NULL DEFAULT 'received'
            CONSTRAINT ck_capex_tender_docs_status
            CHECK (status IN ('received', 'reviewed')),
          reviewed_by uuid,
          reviewed_at timestamptz,
          added_by uuid,
          added_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_capex_tender_docs_document UNIQUE (document_id),
          CONSTRAINT ck_capex_tender_docs_reviewed
            CHECK ((status = 'reviewed') = (reviewed_at IS NOT NULL))
        );
        CREATE INDEX ix_capex_tender_docs_project
          ON capex_tender_documents (project_id, added_at);

        CREATE TABLE capex_tender_conditions (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          project_id uuid NOT NULL REFERENCES projects (id),
          position integer NOT NULL DEFAULT 0,
          kind varchar(40) NOT NULL
            CONSTRAINT ck_capex_tender_conditions_kind CHECK (kind ~ '^[a-z_]{3,40}$'),
          -- the tender's own wording, not a paraphrase: a paraphrase of a penalty clause
          -- is a liability.
          quoted_text varchar(4000) NOT NULL
            CONSTRAINT ck_capex_tender_conditions_text CHECK (btrim(quoted_text) <> ''),
          source varchar(6) NOT NULL
            CONSTRAINT ck_capex_tender_conditions_source CHECK (source IN ('ai', 'manual')),
          ai_request_id uuid REFERENCES ai_requests (id),
          ai_text varchar(4000),
          -- null until a person rates it. Nothing here computes a clause's risk.
          risk varchar(6)
            CONSTRAINT ck_capex_tender_conditions_risk
            CHECK (risk IS NULL OR risk IN ('high', 'medium', 'low')),
          note varchar(2000) NOT NULL DEFAULT '',
          decision varchar(10) NOT NULL DEFAULT 'pending'
            CONSTRAINT ck_capex_tender_conditions_decision
            CHECK (decision IN ('pending', 'accepted', 'corrected', 'rejected')),
          decided_by uuid,
          decided_at timestamptz,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_capex_tender_conditions_decided
            CHECK ((decision = 'pending') = (decided_at IS NULL)),
          -- an AI row names the request that suggested it; a hand-typed one cannot.
          CONSTRAINT ck_capex_tender_conditions_provenance
            CHECK ((source = 'ai') = (ai_request_id IS NOT NULL)),
          CONSTRAINT ck_capex_tender_conditions_ai_text
            CHECK (source = 'ai' OR ai_text IS NULL)
        );
        CREATE INDEX ix_capex_tender_conditions_project
          ON capex_tender_conditions (project_id, position);
        """
    )
    op.execute(
        enable_rls("capex_tender_documents", {"capex_tender_documents_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("capex_tender_documents", ["SELECT", "INSERT", "UPDATE"]))
    op.execute(
        enable_rls("capex_tender_conditions", {"capex_tender_conditions_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("capex_tender_conditions", ["SELECT", "INSERT", "UPDATE", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE capex_tender_conditions, capex_tender_documents")
