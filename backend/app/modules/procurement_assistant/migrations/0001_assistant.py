"""procurement_assistant: what a person asked (the AI Procurement Assistant screen)

- assistant_conversations: one thread of questions, belonging to one person.
- assistant_messages: each question, in the words it was asked, and what became of it.

**An answer is never stored.** Every figure in one belongs to the module that recorded it,
and what a person may see can change after they asked. A stored answer would go on showing
a project to somebody taken off it. So the history keeps the question, and opening it
answers it again, today, under today's permissions.

Forced RLS on both `org_id` and `user_id`: a conversation is visible to the person who had
it and to nobody else in the company, the Super Admin included.

Revision ID: ast_0001
Revises:
Create Date: 2026-12-29
"""

from alembic import op

from app.core.sql import APP_ROLE, TENANT, enable_rls, grant_app

revision = "ast_0001"
down_revision = None
branch_labels = ("procurement_assistant",)
depends_on = ("org_0001", "prj_0001")

OWN = f"({TENANT}) AND user_id = nullif(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE assistant_conversations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          user_id uuid NOT NULL,
          title varchar(120) NOT NULL
            CONSTRAINT ck_assistant_title CHECK (btrim(title) <> ''),
          created_at timestamptz NOT NULL DEFAULT now(),
          last_asked_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_assistant_conversation_owner UNIQUE (id, org_id, user_id)
        );

        CREATE INDEX ix_assistant_conversations_mine
          ON assistant_conversations (org_id, user_id, last_asked_at DESC);

        CREATE TABLE assistant_messages (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES organisations (id),
          user_id uuid NOT NULL,
          conversation_id uuid NOT NULL,
          asked varchar(1000) NOT NULL
            CONSTRAINT ck_assistant_asked CHECK (btrim(asked) <> ''),
          -- Set when a suggested question was tapped rather than typed.
          question_id varchar(64),
          -- The project the person picked, if they picked one.
          project_id uuid REFERENCES projects (id),
          -- What became of it when it was asked. Not the answer: see above.
          outcome varchar(16) NOT NULL
            CONSTRAINT ck_assistant_outcome CHECK (outcome IN
              ('answered', 'unclear', 'needs_ai', 'not_open', 'not_connected', 'read_only')),
          asked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
          -- A question can only join its own asker's conversation.
          CONSTRAINT fk_assistant_message_conversation
            FOREIGN KEY (conversation_id, org_id, user_id)
            REFERENCES assistant_conversations (id, org_id, user_id) ON DELETE CASCADE
        );

        CREATE INDEX ix_assistant_messages_thread
          ON assistant_messages (conversation_id, asked_at);
        """
    )
    for table in ("assistant_conversations", "assistant_messages"):
        op.execute(enable_rls(table, {f"{table}_own": ("ALL", OWN)}))
    op.execute(grant_app("assistant_conversations", ["SELECT", "INSERT", "DELETE"]))
    op.execute(f"GRANT UPDATE (last_asked_at) ON assistant_conversations TO {APP_ROLE};")
    # A question is a record of what was asked: it is never reworded, only removed with
    # its conversation.
    op.execute(grant_app("assistant_messages", ["SELECT", "INSERT"]))


def downgrade() -> None:
    op.execute("DROP TABLE assistant_messages, assistant_conversations;")
