"""vendors: bank accounts (ADR-0004: encrypted at rest, access-restricted, audited)

- The account number is stored only encrypted (app.core.crypto, key outside the
  database) plus its last four digits and a keyed fingerprint for duplicate checks.
- Account details can never be edited: a changed account is a new account, which starts
  "pending_verification". Only GoXL (platform) verifies or rejects. So money can only go
  to an account GoXL has checked (D15: payments to a new account are held).
- Who sees what:
    vendor (own)  : its accounts, masked; adds, marks primary, deactivates
    platform      : all accounts, masked; verifies / rejects
    buyer         : only through vendors_bank_accounts_for_buyer(), only verified
                    accounts, only with an APPROVED relationship; the API further requires
                    the finance permission and audits every full-number view.

Revision ID: ven_0002
Revises: ven_0001
Create Date: 2026-11-25
"""

from alembic import op

from app.core.sql import enable_rls, grant_app

revision = "ven_0002"
down_revision = "ven_0001"
branch_labels = None
depends_on = None

KIND = "coalesce(current_setting('app.org_kind', true), '')"
OWN = "org_id = app_current_org()"
FUNCTION = "vendors_bank_accounts_for_buyer(uuid)"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE vendor_bank_accounts (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES vendor_profiles (org_id),
          account_holder varchar(200) NOT NULL,
          bank_name varchar(120) NOT NULL,
          branch varchar(120),
          ifsc varchar(11) NOT NULL CHECK (ifsc ~ '^[A-Z]{4}0[A-Z0-9]{6}$'),
          account_type varchar(16) NOT NULL
            CHECK (account_type IN ('savings', 'current', 'cash_credit', 'overdraft')),
          account_number_enc bytea NOT NULL,
          account_last4 varchar(4) NOT NULL CHECK (account_last4 ~ '^[0-9]{4}$'),
          account_fingerprint bytea NOT NULL,
          status varchar(24) NOT NULL DEFAULT 'pending_verification'
            CHECK (status IN ('pending_verification', 'verified', 'rejected', 'inactive')),
          status_reason varchar(500),
          is_primary boolean NOT NULL DEFAULT false,
          verified_at timestamptz,
          verified_by uuid,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK (NOT (is_primary AND status = 'inactive'))
        );
        CREATE UNIQUE INDEX uq_vendor_bank_accounts_primary
          ON vendor_bank_accounts (org_id) WHERE is_primary;
        CREATE UNIQUE INDEX uq_vendor_bank_accounts_fingerprint
          ON vendor_bank_accounts (org_id, account_fingerprint) WHERE status <> 'inactive';
        CREATE INDEX ix_vendor_bank_accounts_fingerprint
          ON vendor_bank_accounts (account_fingerprint);

        -- Details are immutable. The vendor may only mark primary or deactivate; only the
        -- platform may verify or reject, and only a pending account.
        CREATE FUNCTION vendors_bank_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'pending_verification' OR NEW.verified_at IS NOT NULL
               OR NEW.verified_by IS NOT NULL THEN
              RAISE EXCEPTION 'a new bank account starts pending verification';
            END IF;
            RETURN NEW;
          END IF;
          IF (NEW.org_id, NEW.account_holder, NEW.bank_name, NEW.branch, NEW.ifsc,
              NEW.account_type, NEW.account_number_enc, NEW.account_last4,
              NEW.account_fingerprint, NEW.created_by, NEW.created_at)
             IS DISTINCT FROM
             (OLD.org_id, OLD.account_holder, OLD.bank_name, OLD.branch, OLD.ifsc,
              OLD.account_type, OLD.account_number_enc, OLD.account_last4,
              OLD.account_fingerprint, OLD.created_by, OLD.created_at) THEN
            RAISE EXCEPTION 'bank account details cannot be changed; add a new account';
          END IF;
          IF app_is_platform() THEN
            IF NEW.is_primary IS DISTINCT FROM OLD.is_primary THEN
              RAISE EXCEPTION 'the platform does not choose a vendor''s primary account';
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                 OLD.status = 'pending_verification'
                 AND NEW.status IN ('verified', 'rejected')) THEN
              RAISE EXCEPTION 'only a pending bank account can be verified or rejected';
            END IF;
          ELSE
            IF (NEW.verified_at, NEW.verified_by) IS DISTINCT FROM
               (OLD.verified_at, OLD.verified_by)
               OR (NEW.status IS DISTINCT FROM OLD.status AND NEW.status <> 'inactive')
               OR (NEW.status_reason IS DISTINCT FROM OLD.status_reason
                   AND NEW.status <> 'inactive') THEN
              RAISE EXCEPTION 'bank account verification is set by the platform';
            END IF;
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER vendor_bank_accounts_guard BEFORE INSERT OR UPDATE
          ON vendor_bank_accounts FOR EACH ROW EXECUTE FUNCTION vendors_bank_guard();
        """
    )
    op.execute(
        f"""
        -- Buyer access: verified accounts of a vendor this buyer has APPROVED. Returns the
        -- ciphertext; decryption happens in the application, which checks the finance
        -- permission and audits the view.
        CREATE FUNCTION vendors_bank_accounts_for_buyer(p_vendor uuid)
        RETURNS TABLE (id uuid, account_holder text, bank_name text, branch text, ifsc text,
                       account_type text, account_last4 text, account_number_enc bytea,
                       is_primary boolean, verified_at timestamptz)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF {KIND} <> 'buyer' OR app_current_org() IS NULL THEN
            RAISE EXCEPTION 'bank details are available to buyers only';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM buyer_vendor_relationships r
                         WHERE r.org_id = app_current_org() AND r.vendor_org_id = p_vendor
                           AND r.status = 'approved') THEN
            RETURN;
          END IF;
          RETURN QUERY
            SELECT b.id, b.account_holder::text, b.bank_name::text, b.branch::text,
                   b.ifsc::text, b.account_type::text, b.account_last4::text,
                   b.account_number_enc, b.is_primary, b.verified_at
            FROM vendor_bank_accounts b
            WHERE b.org_id = p_vendor AND b.status = 'verified'
            ORDER BY b.is_primary DESC, b.created_at;
        END $$;
        """
    )
    op.execute(
        enable_rls(
            "vendor_bank_accounts",
            {
                "vendor_bank_accounts_own_select": ("SELECT", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_bank_accounts_own_insert": ("INSERT", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_bank_accounts_own_update": ("UPDATE", f"{OWN} AND {KIND} = 'vendor'"),
                "vendor_bank_accounts_platform_select": ("SELECT", "app_is_platform()"),
                "vendor_bank_accounts_platform_update": ("UPDATE", "app_is_platform()"),
            },
        )
    )
    op.execute(grant_app("vendor_bank_accounts", ["SELECT", "INSERT", "UPDATE"]))
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO goxl_app;")
    op.execute("REVOKE ALL ON FUNCTION vendors_bank_guard() FROM PUBLIC;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.execute("DROP TABLE vendor_bank_accounts")
    op.execute("DROP FUNCTION vendors_bank_guard()")
