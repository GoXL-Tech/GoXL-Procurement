"""notifications: let the eleventh reminder event be stored (founder decision V10).

Two tables name the reminder events they accept in a CHECK constraint:

* `notification_rule_events` — which events a company watches (Rules tab);
* `notification_deliveries` — the event each delivery was for (Sent Log).

Both listed the ten events of the prototype. `vendor_doc_expiry` ("Vendor certificate
expiry") is the eleventh, decided by the founder on 10 Dec 2026 (V10) and supplied by the
Vendors module, so both constraints have to accept it before a company can switch it on or
a reminder can be logged.

Only the two constraints change: no column, index, policy or grant is touched and **no row
is read, written or deleted**. Every existing row already satisfies the wider list, so the
constraints are re-created in place and the ten events a company has already saved keep
their rows and their saved on / off value.

The downgrade puts the ten-event list back. It does not delete anything: if a company has
already saved `vendor_doc_expiry`, or a reminder for it has been logged, the downgrade
fails and says so rather than quietly dropping a company's setting or its delivery
history. Remove those rows deliberately first if the downgrade is really wanted.

Revision ID: not_0006
Revises: not_0005
Create Date: 2026-12-11
"""

from alembic import op

revision = "not_0006"
down_revision = "not_0005"
branch_labels = None
depends_on = None

# The ten of the prototype (migrations not_0002 / not_0003) ...
TEN = (
    "bill_overdue",
    "bill_due",
    "rfq_deadline",
    "delivery",
    "approval",
    "po_ack",
    "bulk_expiry",
    "invoice_issue",
    "gst_risk",
    "low_stock",
)
# ... and the eleventh. Kept spelled out here, not imported from `rules.py`, so this
# migration always describes the schema as it was on the day it was written.
NEW = ("vendor_doc_expiry",)

OLD_LIST = ", ".join(f"'{e}'" for e in TEN)
NEW_LIST = ", ".join(f"'{e}'" for e in TEN + NEW)

CONSTRAINTS = (
    ("notification_rule_events", "ck_notification_rule_events_type", "event_type"),
    ("notification_deliveries", "ck_notification_deliveries_kind", "event_kind"),
)


def _rewrite(events: str) -> None:
    for table, name, column in CONSTRAINTS:
        op.execute(
            f"ALTER TABLE {table} DROP CONSTRAINT {name};"
            f" ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({events}));"
        )


def upgrade() -> None:
    _rewrite(NEW_LIST)


def downgrade() -> None:
    _rewrite(OLD_LIST)
