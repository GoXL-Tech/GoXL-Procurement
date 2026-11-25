"""documents: file metadata (the bytes live in object storage)

- Forced RLS on org_id: an organisation sees only its own files.
- Files are write-once: only scan status and soft deletion may change afterwards
  (trigger); a deletion cannot be undone. Bytes are kept (retention: BRG-P3).
- documents_shared_meta(): metadata of a file in *another* organisation, needed when an
  owning module has decided to share it (e.g. a vendor's GST certificate shown to the
  GoXL verifier). The caller must name the file id, its organisation and its owning
  module; the owning module is responsible for the access decision (spec: "documents
  does not decide who may see a business record").

Revision ID: doc_0001
Revises:
Create Date: 2026-11-25
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "doc_0001"
down_revision = None
branch_labels = ("documents",)
depends_on = ("org_0001", "core_0001")

FUNCTION = "documents_shared_meta(uuid, uuid, text)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE documents (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          owner_module varchar(64) NOT NULL,
          purpose varchar(64) NOT NULL,
          subject_type varchar(64),
          subject_id varchar(64),
          original_filename varchar(255) NOT NULL,
          safe_filename varchar(160) NOT NULL,
          file_type varchar(8) NOT NULL,
          content_type varchar(128) NOT NULL,
          size_bytes bigint NOT NULL CHECK (size_bytes > 0),
          sha256 bytea NOT NULL CHECK (length(sha256) = 32),
          storage_key varchar(200) NOT NULL UNIQUE,
          scan_status varchar(16) NOT NULL DEFAULT 'not_scanned'
            CHECK (scan_status IN ('not_scanned', 'clean', 'infected')),
          uploaded_by uuid,
          uploaded_at timestamptz NOT NULL DEFAULT now(),
          deleted_at timestamptz,
          deleted_by uuid
        );
        CREATE INDEX ix_documents_subject
          ON documents (org_id, owner_module, subject_type, subject_id);
        CREATE INDEX ix_documents_sha ON documents (org_id, owner_module, sha256);

        CREATE FUNCTION documents_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF (NEW.id, NEW.org_id, NEW.owner_module, NEW.purpose, NEW.subject_type,
              NEW.subject_id, NEW.original_filename, NEW.safe_filename, NEW.file_type,
              NEW.content_type, NEW.size_bytes, NEW.sha256, NEW.storage_key,
              NEW.uploaded_by, NEW.uploaded_at)
             IS DISTINCT FROM
             (OLD.id, OLD.org_id, OLD.owner_module, OLD.purpose, OLD.subject_type,
              OLD.subject_id, OLD.original_filename, OLD.safe_filename, OLD.file_type,
              OLD.content_type, OLD.size_bytes, OLD.sha256, OLD.storage_key,
              OLD.uploaded_by, OLD.uploaded_at) THEN
            RAISE EXCEPTION 'documents are write-once';
          END IF;
          IF OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
            RAISE EXCEPTION 'a deleted document cannot be restored';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER documents_guard BEFORE UPDATE ON documents
          FOR EACH ROW EXECUTE FUNCTION documents_guard();

        CREATE FUNCTION documents_shared_meta(p_id uuid, p_org uuid, p_module text)
        RETURNS TABLE (id uuid, org_id uuid, owner_module text, purpose text,
                       subject_type text, subject_id text, safe_filename text,
                       file_type text, content_type text, size_bytes bigint,
                       sha256 bytea, storage_key text, scan_status text,
                       uploaded_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT d.id, d.org_id, d.owner_module::text, d.purpose::text, d.subject_type::text,
                 d.subject_id::text, d.safe_filename::text, d.file_type::text,
                 d.content_type::text, d.size_bytes, d.sha256, d.storage_key::text,
                 d.scan_status::text, d.uploaded_at
          FROM documents d
          WHERE d.id = p_id AND d.org_id = p_org AND d.owner_module = p_module
            AND d.deleted_at IS NULL
        $$;
        """
    )
    op.execute(
        enable_rls(
            "documents",
            {
                "documents_tenant_select": ("SELECT", TENANT),
                "documents_tenant_insert": ("INSERT", TENANT),
                "documents_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("documents", ["SELECT", "INSERT", "UPDATE"]))
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO goxl_app;")
    op.execute("REVOKE ALL ON FUNCTION documents_guard() FROM PUBLIC;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.execute("DROP TABLE documents")
    op.execute("DROP FUNCTION documents_guard()")
