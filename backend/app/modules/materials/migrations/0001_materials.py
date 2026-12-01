"""materials: the Material Master catalogue (screen 10).

Two levels, as the specification describes:

- material_categories: how a company groups its materials. `source` says whether a category
  came from a reference list or the company made it. **Nothing is seeded**: who owns the
  shared taxonomy for materials, services and vendor categories is still open (BRG-O2), so
  this phase does not invent one.
- material_items: what a material is - its code, description, unit of measure, HSN code,
  approved brands and whether it is still in use. One code per company.
- material_project_lines: the rates and the approved quantity for one material on one
  project. The same steel section can have different rates on two projects.

Business rules that are still open are **not** decided here:

- BRG-M1 (item-code scheme): the code is supplied by the caller; nothing generates one.
- BRG-M4 (HSN check): digits only, which is the agreed part; the exact length is still to be
  confirmed, so the column holds up to 8 digits and the check only insists on digits.
- BRG-M5 (approved brands): a free list of names.
- BRG-M6 (remaining budget formula): not stored and not derived anywhere.
- BRG-M8 (benchmark rate source): only "manual" is allowed until another source exists.

Quantities ordered and received, price history and bulk imports are later phases, so their
tables are not created here.

Forced RLS on `org_id` everywhere: a company sees only its own materials. A category or an
item is referenced together with `org_id`, so a row can never point at another company's
row even if the policies were bypassed.

Revision ID: mat_0001
Revises:
Create Date: 2026-12-01
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "mat_0001"
down_revision = None
branch_labels = ("materials",)
depends_on = ("core_0001", "org_0001")

CATEGORY_SOURCES = "('reference', 'organisation')"
ITEM_STATUSES = "('active', 'inactive')"
LINE_SOURCES = "('manual', 'boq', 'import')"
TABLES = ("material_categories", "material_items", "material_project_lines")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE material_categories (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            code varchar(32) NOT NULL,
            name varchar(120) NOT NULL,
            source varchar(16) NOT NULL DEFAULT 'organisation',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            CONSTRAINT uq_material_categories_code UNIQUE (org_id, code),
            -- Lets a child row name the company as well as the row it points at.
            CONSTRAINT uq_material_categories_org_id UNIQUE (org_id, id),
            CONSTRAINT ck_material_categories_source CHECK (source IN {CATEGORY_SOURCES}),
            CONSTRAINT ck_material_categories_code CHECK (btrim(code) <> ''),
            CONSTRAINT ck_material_categories_name CHECK (btrim(name) <> '')
        );

        CREATE TABLE material_items (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            item_code varchar(40) NOT NULL,
            description varchar(300) NOT NULL,
            specification varchar(1000),
            category_id uuid,
            uom varchar(16) NOT NULL,
            hsn_code varchar(8),
            approved_brands text[] NOT NULL DEFAULT '{{}}',
            status varchar(8) NOT NULL DEFAULT 'active',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid,
            CONSTRAINT uq_material_items_item_code UNIQUE (org_id, item_code),
            CONSTRAINT uq_material_items_org_id UNIQUE (org_id, id),
            -- A category of this company only.
            CONSTRAINT fk_material_items_category FOREIGN KEY (org_id, category_id)
                REFERENCES material_categories (org_id, id),
            CONSTRAINT ck_material_items_status CHECK (status IN {ITEM_STATUSES}),
            CONSTRAINT ck_material_items_item_code CHECK (btrim(item_code) <> ''),
            CONSTRAINT ck_material_items_description CHECK (btrim(description) <> ''),
            CONSTRAINT ck_material_items_uom CHECK (btrim(uom) <> ''),
            -- BRG-M4: digits only. The agreed length is still to be confirmed.
            CONSTRAINT ck_material_items_hsn CHECK (hsn_code IS NULL OR hsn_code ~ '^[0-9]+$')
        );
        CREATE INDEX ix_material_items_catalogue
          ON material_items (org_id, status, item_code);
        CREATE INDEX ix_material_items_category ON material_items (org_id, category_id);

        CREATE TABLE material_project_lines (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            -- No foreign key: the projects module is not built yet, and this phase does no
            -- cross-module work. The project is checked when that module publishes a
            -- lookup.
            project_id uuid NOT NULL,
            item_id uuid NOT NULL,
            tender_rate_paise bigint,
            capex_rate_paise bigint,
            benchmark_rate_paise bigint,
            -- BRG-M8: a person types the benchmark rate in; no other source exists yet.
            benchmark_source varchar(16) NOT NULL DEFAULT 'manual',
            approved_qty numeric(18, 4),
            source varchar(8) NOT NULL DEFAULT 'manual',
            source_ref varchar(64),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid,
            CONSTRAINT uq_material_project_lines_item UNIQUE (org_id, project_id, item_id),
            -- An item of this company only.
            CONSTRAINT fk_material_project_lines_item FOREIGN KEY (org_id, item_id)
                REFERENCES material_items (org_id, id),
            CONSTRAINT ck_material_project_lines_source CHECK (source IN {LINE_SOURCES}),
            CONSTRAINT ck_material_project_lines_benchmark_source
                CHECK (benchmark_source IN ('manual')),
            CONSTRAINT ck_material_project_lines_rates CHECK (
                coalesce(tender_rate_paise, 0) >= 0 AND coalesce(capex_rate_paise, 0) >= 0
                AND coalesce(benchmark_rate_paise, 0) >= 0
            ),
            CONSTRAINT ck_material_project_lines_qty CHECK (coalesce(approved_qty, 0) >= 0)
        );
        CREATE INDEX ix_material_project_lines_project
          ON material_project_lines (org_id, project_id, item_id);
        """
    )
    for table in TABLES:
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        # No DELETE: an item that requisitions or orders already use must be switched off,
        # not removed (specification, behaviour 1).
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute(
        "DROP TABLE material_project_lines;"
        " DROP TABLE material_items;"
        " DROP TABLE material_categories;"
    )
