"""branding: one row per company for its name, colours, typeface and logo

A company that never opened the screen has no row, and looks the way the product does.
Restoring the original theme deletes the row. Only the company itself reads or writes it.

The logo is kept in the row: it is a small picture (the screen makes it at most 320 pixels
on its longer side) that every page of the company shows.

Revision ID: brd_0001
Revises:
Create Date: 2027-01-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "brd_0001"
down_revision = None
branch_labels = ("branding",)
depends_on = ("core_0001", "org_0001", "idn_0001")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE organisation_brands (
          org_id uuid PRIMARY KEY REFERENCES organisations (id),
          display_name varchar(40)
            CONSTRAINT ck_organisation_brands_name CHECK (btrim(display_name) <> ''),
          primary_colour char(7) NOT NULL
            CONSTRAINT ck_organisation_brands_primary CHECK (primary_colour ~ '^#[0-9A-F]{6}$'),
          accent_colour char(7) NOT NULL
            CONSTRAINT ck_organisation_brands_accent CHECK (accent_colour ~ '^#[0-9A-F]{6}$'),
          typeface varchar(40) NOT NULL,
          logo_png bytea
            CONSTRAINT ck_organisation_brands_logo CHECK (octet_length(logo_png) <= 200000),
          updated_at timestamptz NOT NULL DEFAULT now(),
          updated_by uuid REFERENCES users (id) ON DELETE SET NULL
        );
        """
    )
    op.execute(enable_rls("organisation_brands", {"organisation_brands_tenant": ("ALL", TENANT)}))
    op.execute(grant_app("organisation_brands", ["SELECT", "INSERT", "UPDATE", "DELETE"]))


def downgrade() -> None:
    op.execute("DROP TABLE organisation_brands")
