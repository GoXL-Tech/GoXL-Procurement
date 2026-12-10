"""payables: GST Verification part 2 - vendors' filing proofs

Prototype, GST Verification "Vendor GST compliance" tab and the Vendor Portal's GST tab:
a vendor whose invoices are not in the company's GSTR-2B uploads its filing acknowledgement
(ARN, or the challan CPIN) for the return month; Finance verifies it. Verified, the month's
invoices that were missing from GSTR-2B count as reconciled and their GST hold is lifted
(screen-specifications.md §20: "Ask vendor to file or pay GST, Verify the proof a vendor
uploads"; BR-504, BR-505).

- gst_filing_proofs: one proof per vendor and return month at a time (a rejected one can be
  replaced), with who submitted, verified or rejected it and why. Forced RLS on the company:
  the vendor writes it while working inside the company's records.

Revision ID: pay_0007
Revises: pay_0006
Create Date: 2026-12-10
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "pay_0007"
down_revision = "pay_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE gst_filing_proofs (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          vendor_org_id uuid NOT NULL REFERENCES organisations (id),
          return_month varchar(7) NOT NULL CHECK (return_month ~ '^[0-9]{4}-[0-9]{2}$'),
          arn varchar(20) NOT NULL,
          note varchar(500),
          status varchar(16) NOT NULL DEFAULT 'submitted'
            CHECK (status IN ('submitted', 'verified', 'rejected')),
          submitted_by uuid NOT NULL,
          submitted_at timestamptz NOT NULL DEFAULT now(),
          decided_by uuid,
          decided_at timestamptz,
          reject_reason varchar(500)
        );
        CREATE UNIQUE INDEX uq_gst_filing_proofs_live
          ON gst_filing_proofs (org_id, vendor_org_id, return_month)
          WHERE status <> 'rejected';
        """
    )
    op.execute(
        enable_rls(
            "gst_filing_proofs",
            {
                "gst_filing_proofs_tenant_select": ("SELECT", TENANT),
                "gst_filing_proofs_tenant_insert": ("INSERT", TENANT),
                "gst_filing_proofs_tenant_update": ("UPDATE", TENANT),
            },
        )
    )
    op.execute(grant_app("gst_filing_proofs", ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute("DROP TABLE gst_filing_proofs;")
