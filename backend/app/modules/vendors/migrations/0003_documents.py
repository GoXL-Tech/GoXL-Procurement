"""vendors: compliance documents (GST certificate, PAN, cancelled cheque, certificates)

Files live in the documents platform module (owner_module 'vendors'); this table records
what each file is for and GoXL's review of it.

| Who | Sees / does |
|---|---|
| vendor (own) | uploads; withdraws a pending or rejected one; a new GST certificate, PAN or cheque supersedes the previous one |
| platform | all; accepts or rejects (reason) a pending document |
| buyer | accepted documents (never cheques) of vendors it has a relationship with past the invitation stage |

D14 (proposed default, applied): GoXL approves a vendor only with an accepted GST
certificate and PAN; it verifies a bank account only with an accepted cancelled cheque
for that account.

Revision ID: ven_0003
Revises: ven_0002
Create Date: 2026-11-25
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "ven_0003"
down_revision = "ven_0002"
branch_labels = None
depends_on = ("doc_0001",)

KIND = "coalesce(current_setting('app.org_kind', true), '')"
OWN = "org_id = app_current_org()"
TYPES = "('gst_certificate', 'pan_card', 'cancelled_cheque', 'certificate', 'other')"
STATUSES = "('pending_review', 'accepted', 'rejected', 'superseded', 'withdrawn')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE vendor_documents (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES vendor_profiles (org_id),
          doc_type varchar(24) NOT NULL CHECK (doc_type IN {TYPES}),
          document_id uuid NOT NULL UNIQUE REFERENCES documents (id),
          bank_account_id uuid REFERENCES vendor_bank_accounts (id),
          title varchar(200),
          valid_until date,
          filename varchar(160) NOT NULL,
          file_type varchar(8) NOT NULL,
          size_bytes bigint NOT NULL,
          status varchar(16) NOT NULL DEFAULT 'pending_review' CHECK (status IN {STATUSES}),
          review_reason varchar(500),
          reviewed_by uuid,
          reviewed_at timestamptz,
          uploaded_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK ((doc_type = 'cancelled_cheque') = (bank_account_id IS NOT NULL))
        );
        CREATE INDEX ix_vendor_documents_org ON vendor_documents (org_id, doc_type, status);

        CREATE FUNCTION vendors_document_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'pending_review' OR NEW.reviewed_at IS NOT NULL
               OR NEW.reviewed_by IS NOT NULL THEN
              RAISE EXCEPTION 'a new document starts pending review';
            END IF;
            RETURN NEW;
          END IF;
          IF (NEW.id, NEW.org_id, NEW.doc_type, NEW.document_id, NEW.bank_account_id,
              NEW.title, NEW.valid_until, NEW.filename, NEW.file_type, NEW.size_bytes,
              NEW.uploaded_by, NEW.created_at)
             IS DISTINCT FROM
             (OLD.id, OLD.org_id, OLD.doc_type, OLD.document_id, OLD.bank_account_id,
              OLD.title, OLD.valid_until, OLD.filename, OLD.file_type, OLD.size_bytes,
              OLD.uploaded_by, OLD.created_at) THEN
            RAISE EXCEPTION 'document details cannot be changed; upload a new document';
          END IF;
          IF NEW.status = OLD.status THEN
            RETURN NEW;
          END IF;
          IF app_is_platform() THEN
            IF NOT (OLD.status = 'pending_review' AND NEW.status IN ('accepted', 'rejected')) THEN
              RAISE EXCEPTION 'only a pending document can be accepted or rejected';
            END IF;
          ELSE
            IF (NEW.reviewed_at, NEW.reviewed_by, NEW.review_reason)
               IS DISTINCT FROM (OLD.reviewed_at, OLD.reviewed_by, OLD.review_reason)
               OR NOT (
                 (NEW.status = 'superseded'
                  AND OLD.status IN ('pending_review', 'accepted', 'rejected'))
                 OR (NEW.status = 'withdrawn' AND OLD.status IN ('pending_review', 'rejected'))
               ) THEN
              RAISE EXCEPTION 'document review is done by the platform';
            END IF;
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER vendor_documents_guard BEFORE INSERT OR UPDATE ON vendor_documents
          FOR EACH ROW EXECUTE FUNCTION vendors_document_guard();
        """
    )
    op.execute(
        enable_rls(
            "vendor_documents",
            {
                "vendor_documents_own_select": ("SELECT", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_documents_own_insert": ("INSERT", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_documents_own_update": ("UPDATE", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_documents_platform_select": ("SELECT", "app_is_platform()"),
                "vendor_documents_platform_update": ("UPDATE", "app_is_platform()"),
                "vendor_documents_buyer_select": (
                    "SELECT",
                    f"{KIND} = 'buyer' AND status = 'accepted'"
                    " AND doc_type <> 'cancelled_cheque'"
                    " AND EXISTS (SELECT 1 FROM buyer_vendor_relationships r"
                    " WHERE r.org_id = app_current_org()"
                    " AND r.vendor_org_id = vendor_documents.org_id"
                    " AND r.status IN ('pending_approval', 'info_requested', 'approved',"
                    " 'suspended'))",
                ),
            },
        )
    )
    op.execute(grant_app("vendor_documents", ["SELECT", "INSERT", "UPDATE"]))
    op.execute("REVOKE ALL ON FUNCTION vendors_document_guard() FROM PUBLIC;")


def downgrade() -> None:
    op.execute("DROP TABLE vendor_documents")
    op.execute("DROP FUNCTION vendors_document_guard()")
