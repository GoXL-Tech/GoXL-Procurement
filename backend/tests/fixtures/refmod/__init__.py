"""Test-only reference module. Its table is created by the test harness, not migrations."""

TABLE_SQL = """
CREATE TABLE ref_items (
  id uuid PRIMARY KEY,
  org_id uuid NOT NULL REFERENCES organisations (id),
  name varchar(200) NOT NULL
);
"""
