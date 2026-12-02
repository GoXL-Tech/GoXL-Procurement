"""services: the Service Master catalogue (screen 10, service side).

A service is not a product, so this module keeps only what a service needs:

- service_categories: how a company groups its services. `source` says whether a category
  came from a reference list or the company made it. **Nothing is seeded**: who owns the
  shared taxonomy for materials, services and vendor categories is still open (BRG-O2).
- service_items: the service code, its title, the scope of work, its unit of measurement,
  its SAC code, and whether it is still in use. One code per company. No HSN code, no
  brands and no stock: those belong to materials.
- service_project_lines: the tender rate, the CAPEX rate and the approved quantity for one
  service on one project. The same scope of work can carry different rates on two projects.

Business rules that are still open are **not** decided here:

- BRG-M1 (code scheme): the service code is supplied by the caller; nothing generates one.
- BRG-M3 (service or material): nothing classifies a line automatically.
- BRG-M4 (SAC check): digits only, which is the agreed part; the exact length is still to be
  confirmed, so the column holds up to 8 digits and the check only insists on digits.
- BRG-M6 (approved scope value and balance formulas): no such figure is worked out.

Awarded quantities, the balance to award and bulk import are later phases, so their tables
are not created here.

Forced RLS on `org_id` everywhere: a company sees only its own services. A category or an
item is referenced together with `org_id`, so a row can never point at another company's
row even if the policies were bypassed.

Revision ID: svc_0001
Revises:
Create Date: 2026-12-02
"""

from alembic import op

from app.core.sql import TENANT, enable_rls, grant_app

revision = "svc_0001"
down_revision = None
branch_labels = ("services",)
depends_on = ("core_0001", "org_0001")

CATEGORY_SOURCES = "('reference', 'organisation')"
ITEM_STATUSES = "('active', 'inactive')"
LINE_SOURCES = "('manual', 'boq', 'import')"
TABLES = ("service_categories", "service_items", "service_project_lines")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE service_categories (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            code varchar(32) NOT NULL,
            name varchar(120) NOT NULL,
            source varchar(16) NOT NULL DEFAULT 'organisation',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            CONSTRAINT uq_service_categories_code UNIQUE (org_id, code),
            -- Lets a child row name the company as well as the row it points at.
            CONSTRAINT uq_service_categories_org_id UNIQUE (org_id, id),
            CONSTRAINT ck_service_categories_source CHECK (source IN {CATEGORY_SOURCES}),
            CONSTRAINT ck_service_categories_code CHECK (btrim(code) <> ''),
            CONSTRAINT ck_service_categories_name CHECK (btrim(name) <> '')
        );

        CREATE TABLE service_items (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            service_code varchar(40) NOT NULL,
            title varchar(200) NOT NULL,
            scope_of_work varchar(4000),
            category_id uuid,
            unit varchar(16) NOT NULL,
            sac_code varchar(8),
            status varchar(8) NOT NULL DEFAULT 'active',
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid,
            CONSTRAINT uq_service_items_service_code UNIQUE (org_id, service_code),
            CONSTRAINT uq_service_items_org_id UNIQUE (org_id, id),
            -- A category of this company only.
            CONSTRAINT fk_service_items_category FOREIGN KEY (org_id, category_id)
                REFERENCES service_categories (org_id, id),
            CONSTRAINT ck_service_items_status CHECK (status IN {ITEM_STATUSES}),
            CONSTRAINT ck_service_items_service_code CHECK (btrim(service_code) <> ''),
            CONSTRAINT ck_service_items_title CHECK (btrim(title) <> ''),
            CONSTRAINT ck_service_items_unit CHECK (btrim(unit) <> ''),
            -- BRG-M4: digits only. The agreed length is still to be confirmed.
            CONSTRAINT ck_service_items_sac CHECK (sac_code IS NULL OR sac_code ~ '^[0-9]+$')
        );
        CREATE INDEX ix_service_items_catalogue
          ON service_items (org_id, status, service_code);
        CREATE INDEX ix_service_items_category ON service_items (org_id, category_id);

        CREATE TABLE service_project_lines (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES organisations (id),
            -- No foreign key: the projects module is not built yet, and this phase does no
            -- cross-module work. The project is checked through the project directory port.
            project_id uuid NOT NULL,
            item_id uuid NOT NULL,
            tender_rate_paise bigint,
            capex_rate_paise bigint,
            approved_qty numeric(18, 4),
            source varchar(8) NOT NULL DEFAULT 'manual',
            source_ref varchar(64),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by uuid,
            CONSTRAINT uq_service_project_lines_item UNIQUE (org_id, project_id, item_id),
            CONSTRAINT uq_service_project_lines_org_id UNIQUE (org_id, id),
            -- A service of this company only.
            CONSTRAINT fk_service_project_lines_item FOREIGN KEY (org_id, item_id)
                REFERENCES service_items (org_id, id),
            CONSTRAINT ck_service_project_lines_source CHECK (source IN {LINE_SOURCES}),
            CONSTRAINT ck_service_project_lines_rates CHECK (
                coalesce(tender_rate_paise, 0) >= 0 AND coalesce(capex_rate_paise, 0) >= 0
            ),
            CONSTRAINT ck_service_project_lines_qty CHECK (coalesce(approved_qty, 0) >= 0)
        );
        CREATE INDEX ix_service_project_lines_project
          ON service_project_lines (org_id, project_id, item_id);
        """
    )
    for table in TABLES:
        op.execute(enable_rls(table, {f"{table}_tenant": ("ALL", TENANT)}))
        # No DELETE: a service a requisition, RFQ or order already uses must be switched
        # off, not removed.
        op.execute(grant_app(table, ["SELECT", "INSERT", "UPDATE"]))


def downgrade() -> None:
    op.execute(
        "DROP TABLE service_project_lines; DROP TABLE service_items; DROP TABLE service_categories;"
    )
