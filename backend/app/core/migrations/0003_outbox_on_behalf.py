"""core: one guarded way to publish an event into another organisation's stream

A vendor is its own tenant. When a vendor acts on a buying company's record — submits a
quotation, acknowledges a purchase order — the change itself is written by a module's
`SECURITY DEFINER` function, because row-level security would otherwise refuse it. The
*event* could not follow: `app.core.events.publish` runs as the application role, and the
outbox's INSERT policy only accepts a row whose `org_id` is the writing session's own. So
the fact reached the buyer's tables but never its event stream, and nothing downstream —
no notice, no count, no consumer — could react to it.

`outbox_publish_on_behalf` is that missing half, and the point of it is the guard.

**It is not granted to `goxl_app`.** The application role serves every HTTP request,
including a vendor's, so a function it could call would be a function a vendor could call
with arguments of its own — and the first thing to forge would be
`workflow.approval_decided`, which settles approvals. Instead the grant is left off
entirely: `EXECUTE` is checked against the *definer* of the calling function, so this is
reachable only from inside another `SECURITY DEFINER` function owned by the same role —
one written in a migration and reviewed. A vendor can therefore cause exactly the events
such a function chooses to write, with a payload that function builds from the row it has
just written, and nothing else.

One further rule, cheap to enforce here and worth having: the event type must be
`<module>.<name>` and the module part must equal `p_module`, so a module's own function
cannot name another module's event even by accident.

What is deliberately **not** checked here is that `p_org` exists. Core sits below the
`organisations` module and its migration branch, and `outbox_events.org_id` carries no
foreign key for the same reason. An event addressed to an organisation that is not there
is caught by the relay, which dead-letters it with an audit entry after its attempts.

Everything that is not cross-tenant keeps using `app.core.events.publish`. This is for the
one case that cannot: a vendor's write into a buying company.

Revision ID: core_0003
Revises: core_0002
Create Date: 2026-12-07
"""

from alembic import op

revision = "core_0003"
down_revision = "core_0002"
branch_labels = None
depends_on = None

SIGNATURE = "outbox_publish_on_behalf(uuid, text, text, integer, jsonb)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION outbox_publish_on_behalf(
          p_org uuid, p_module text, p_event_type text, p_version integer, p_payload jsonb)
        RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE new_id bigint;
        BEGIN
          IF p_org IS NULL OR p_module IS NULL OR p_event_type IS NULL THEN
            RAISE EXCEPTION 'organisation, module and event type are all required';
          END IF;
          IF split_part(p_event_type, '.', 1) <> p_module THEN
            RAISE EXCEPTION 'event type % does not belong to module %', p_event_type, p_module;
          END IF;
          INSERT INTO outbox_events (org_id, module, event_type, event_version, payload)
          VALUES (p_org, p_module, p_event_type, p_version, coalesce(p_payload, '{}'::jsonb))
          RETURNING id INTO new_id;
          RETURN new_id;
        END $$;
        """
    )
    # No GRANT to goxl_app, on purpose: see the note at the top of this file. Only a
    # SECURITY DEFINER function owned by this same role may call it.
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SIGNATURE}")
