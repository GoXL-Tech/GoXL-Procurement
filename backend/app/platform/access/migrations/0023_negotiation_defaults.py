"""access: Negotiation & Auction role defaults (role-screen-access.md)

- negotiation.view (the screen): CEO, Procurement Manager, Procurement Officer, Engineering
  Head, Accounts & Finance.
- negotiation.propose ("Propose a negotiation"): Procurement Manager, Procurement Officer.
- negotiation.approve_technical ("Technical OK for negotiation"): Engineering Head.
- negotiation.approve_commercial ("Procurement OK for negotiation"): Procurement Manager.
- negotiation.run ("Run a negotiation / auction"): Procurement Manager.
- negotiation.settings (the company's auction rules): nobody by default.

The Super Admin holds every permission by rule (ADR-0016).

Revision ID: acc_0023
Revises: acc_0022
Create Date: 2026-12-25
"""

from alembic import op

revision = "acc_0023"
down_revision = "acc_0022"
branch_labels = None
depends_on = None

SRC = "role-screen-access.md (Negotiation & Auction)"
ROWS = (
    ("ceo", "negotiation.view"),
    ("procurement_manager", "negotiation.view"),
    ("procurement_officer", "negotiation.view"),
    ("engineering_head", "negotiation.view"),
    ("accounts_finance", "negotiation.view"),
    ("procurement_manager", "negotiation.propose"),
    ("procurement_officer", "negotiation.propose"),
    ("engineering_head", "negotiation.approve_technical"),
    ("procurement_manager", "negotiation.approve_commercial"),
    ("procurement_manager", "negotiation.run"),
)


def upgrade() -> None:
    values = ", ".join(f"('{r}', '{p}', '{SRC}')" for r, p in ROWS)
    op.execute(
        "INSERT INTO role_default_permissions (role_code, permission_id, source)"
        f" VALUES {values} ON CONFLICT DO NOTHING;"
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_default_permissions WHERE permission_id LIKE 'negotiation.%';")
