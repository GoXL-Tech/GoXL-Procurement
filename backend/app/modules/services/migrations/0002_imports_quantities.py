"""services: bulk imports and the awarded-quantity ledger.

- service_imports: one record per uploaded sheet. The rows that passed the checks are kept
  with the record and **nothing reaches the catalogue until a person confirms** them. The
  refused rows are kept too, with the reason for each, so the person can see what to fix.
- service_quantity_ledger: how much of a service on a project has been awarded or
  cancelled. Append-only, one row per source event, so the same event reported twice is
  counted once. **Nothing fills it yet**: the Service Orders module is not built, and this
  phase invents no awards.

Revision ID: svc_0002
Revises: svc_0001
Create Date: 2026-12-04
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "svc_0002"
down_revision = "svc_0001"
branch_labels = None
depends_on = ("doc_0001",)

IMPORT_KINDS = "('items', 'project_lines')"
IMPORT_STATUSES = "('checked', 'applied', 'cancelled')"
LEDGER_KINDS = "('awarded', 'cancelled')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE service_imports (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            kind varchar(16) NOT NULL,
            project_id uuid,
            document_id uuid REFERENCES documents (id),
            filename varchar(200) NOT NULL,
            status varchar(12) NOT NULL DEFAULT 'checked',
            rows_total integer NOT NULL DEFAULT 0,
            rows_accepted integer NOT NULL DEFAULT 0,
            rows_rejected integer NOT NULL DEFAULT 0,
            errors jsonb NOT NULL DEFAULT '[]',
            accepted_rows jsonb NOT NULL DEFAULT '[]',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            decided_at timestamptz,
            decided_by uuid,
            CONSTRAINT ck_service_imports_kind CHECK (kind IN {IMPORT_KINDS}),
            CONSTRAINT ck_service_imports_status CHECK (status IN {IMPORT_STATUSES}),
            -- A sheet of project rates must say which project it is for.
            CONSTRAINT ck_service_imports_project
                CHECK (kind = 'items' OR project_id IS NOT NULL),
            CONSTRAINT ck_service_imports_counts CHECK (
                rows_total >= 0 AND rows_accepted >= 0 AND rows_rejected >= 0
                AND rows_accepted + rows_rejected <= rows_total
            )
        );
        CREATE INDEX ix_service_imports_recent
          ON service_imports (org_id, created_at DESC, id DESC);

        CREATE TABLE service_quantity_ledger (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            project_line_id uuid NOT NULL,
            kind varchar(12) NOT NULL,
            qty numeric(18, 4) NOT NULL,
            source_module varchar(64) NOT NULL,
            source_event_id varchar(120) NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_service_quantity_ledger_line FOREIGN KEY (org_id, project_line_id)
                REFERENCES service_project_lines (org_id, id),
            CONSTRAINT ck_service_quantity_ledger_kind CHECK (kind IN {LEDGER_KINDS}),
            CONSTRAINT ck_service_quantity_ledger_qty CHECK (qty > 0),
            -- One row per event: the same event twice is counted once.
            CONSTRAINT uq_service_quantity_ledger_event UNIQUE (org_id, source_event_id)
        );
        CREATE INDEX ix_service_quantity_ledger_line
          ON service_quantity_ledger (org_id, project_line_id, kind);
        """
    )
    # An import record changes status when a person confirms or cancels it.
    op.execute(enable_rls("service_imports", {"service_imports_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("service_imports", ["SELECT", "INSERT", "UPDATE"]))
    # The ledger is append-only: a past fact is never rewritten or deleted.
    op.execute(
        enable_rls("service_quantity_ledger", {"service_quantity_ledger_tenant": ("ALL", TENANT)})
    )
    op.execute(grant_app("service_quantity_ledger", ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute("DROP TABLE service_quantity_ledger; DROP TABLE service_imports;")
