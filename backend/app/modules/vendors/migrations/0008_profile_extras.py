"""vendors: contractor kind, operating areas, past experience, delivery mode, vendor since

From the reference prototype's vendor form and vendor detail (frontend/prototype, vendor
seed and "Register vendor" form):
- vendor_kind 'contractor' (works contractor), next to material supplier, service
  provider and both.
- operating_states: the states the vendor supplies or works in (fixed list of Indian
  states and union territories, at most 36).
- past_experience: "Past project experience", free text up to 2000 characters.
- delivery_mode: how the vendor delivers (own fleet, logistics partners, ex-works,
  own fleet + rail siding).
- vendor_since (per company): the year this company started working with the vendor.
  Set by the company for vendors it worked with before the system; when empty, the year
  of approval is shown.

Revision ID: ven_0008
Revises: ven_0007
Create Date: 2026-11-25
"""

from alembic import op

revision = "ven_0008"
down_revision = "ven_0007"
branch_labels = None
depends_on = None

KINDS = "('material_supplier', 'service_provider', 'contractor', 'both')"
DELIVERY = "('own_fleet', 'logistics_partners', 'ex_works', 'own_fleet_and_rail')"
STATES = (
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa",
    "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala",
    "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland",
    "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "West Bengal", "Andaman & Nicobar Islands",
    "Chandigarh", "Dadra & Nagar Haveli and Daman & Diu", "Delhi", "Jammu & Kashmir",
    "Ladakh", "Lakshadweep", "Puducherry",
)  # fmt: skip


def upgrade() -> None:
    states = "ARRAY[" + ", ".join(f"'{s}'" for s in STATES) + "]::text[]"
    op.execute(
        f"""
        ALTER TABLE vendor_profiles
          DROP CONSTRAINT vendor_profiles_vendor_kind_check,
          ADD CONSTRAINT vendor_profiles_vendor_kind_check CHECK (vendor_kind IN {KINDS}),
          ADD COLUMN operating_states text[] NOT NULL DEFAULT '{{}}',
          ADD COLUMN past_experience text,
          ADD COLUMN delivery_mode varchar(32),
          ADD CONSTRAINT ck_vendor_profiles_operating_states
            CHECK (operating_states <@ {states} AND cardinality(operating_states) <= 36),
          ADD CONSTRAINT ck_vendor_profiles_past_experience
            CHECK (char_length(past_experience) <= 2000),
          ADD CONSTRAINT ck_vendor_profiles_delivery_mode CHECK (delivery_mode IN {DELIVERY});
        ALTER TABLE buyer_vendor_relationships
          ADD COLUMN vendor_since smallint,
          ADD CONSTRAINT ck_buyer_vendor_relationships_vendor_since
            CHECK (vendor_since BETWEEN 1950 AND 2100);
        """
    )


def downgrade() -> None:
    raise NotImplementedError("restore from backup to go back before ven_0008")
