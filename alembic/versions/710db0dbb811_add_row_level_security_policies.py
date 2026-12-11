"""add_row_level_security_policies

Revision ID: 710db0dbb811
Revises: 9db776d03f43
Create Date: 2026-12-09 18:36:15.826749

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '710db0dbb811'
down_revision: Union[str, Sequence[str], None] = '9db776d03f43'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Enable PostgreSQL Row-Level Security for strict cross-user and session isolation."""
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'safe_agent_app') THEN
                CREATE ROLE safe_agent_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )
    op.execute(
        "GRANT USAGE ON SCHEMA public TO safe_agent_app;"
    )
    op.execute(
        "GRANT SELECT ON users, agent_configs, improvement_proposals TO safe_agent_app;"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON conversations, messages, feedback, agent_memory, update_history TO safe_agent_app;"
    )
    op.execute(
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO safe_agent_app;"
    )

    # Enable and force RLS on all user- and session-scoped tables
    for table in ("conversations", "messages", "feedback", "agent_memory", "update_history"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")

    # Conversations: strictly isolated to owning user
    op.execute(
        """
        CREATE POLICY conversations_user_isolation ON conversations
        USING (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
        )
        WITH CHECK (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
        );
        """
    )

    # Messages: strictly isolated to owning user AND (when set) active conversation session
    op.execute(
        """
        CREATE POLICY messages_user_session_isolation ON messages
        USING (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            AND (
                NULLIF(current_setting('app.current_conversation_id', true), '') IS NULL
                OR conversation_id = NULLIF(current_setting('app.current_conversation_id', true), '')::integer
            )
        )
        WITH CHECK (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            AND (
                NULLIF(current_setting('app.current_conversation_id', true), '') IS NULL
                OR conversation_id = NULLIF(current_setting('app.current_conversation_id', true), '')::integer
            )
        );
        """
    )

    # Feedback: strictly isolated to owning user (and active conversation when set)
    op.execute(
        """
        CREATE POLICY feedback_user_isolation ON feedback
        USING (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            AND (
                NULLIF(current_setting('app.current_conversation_id', true), '') IS NULL
                OR conversation_id = NULLIF(current_setting('app.current_conversation_id', true), '')::integer
            )
        )
        WITH CHECK (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            AND (
                NULLIF(current_setting('app.current_conversation_id', true), '') IS NULL
                OR conversation_id = NULLIF(current_setting('app.current_conversation_id', true), '')::integer
            )
        );
        """
    )

    # Agent Memory: strict cross-user isolation + strict cross-session isolation for session-scoped rows
    op.execute(
        """
        CREATE POLICY agent_memory_user_session_isolation ON agent_memory
        USING (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            AND (
                scope = 'user'
                OR conversation_id = NULLIF(current_setting('app.current_conversation_id', true), '')::integer
            )
        )
        WITH CHECK (
            user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            AND (
                scope = 'user'
                OR conversation_id = NULLIF(current_setting('app.current_conversation_id', true), '')::integer
            )
        );
        """
    )

    # Update History: user-scoped rows isolated to owning user
    op.execute(
        """
        CREATE POLICY update_history_user_isolation ON update_history
        USING (
            user_id IS NOT NULL
            AND user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
        )
        WITH CHECK (
            user_id IS NOT NULL
            AND user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
        );
        """
    )


def downgrade() -> None:
    """Remove PostgreSQL Row-Level Security policies and application role."""
    op.execute("DROP POLICY IF EXISTS update_history_user_isolation ON update_history;")
    op.execute("DROP POLICY IF EXISTS agent_memory_user_session_isolation ON agent_memory;")
    op.execute("DROP POLICY IF EXISTS feedback_user_isolation ON feedback;")
    op.execute("DROP POLICY IF EXISTS messages_user_session_isolation ON messages;")
    op.execute("DROP POLICY IF EXISTS conversations_user_isolation ON conversations;")

    for table in ("conversations", "messages", "feedback", "agent_memory", "update_history"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'safe_agent_app') THEN
                REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM safe_agent_app;
                REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM safe_agent_app;
                REVOKE USAGE ON SCHEMA public FROM safe_agent_app;
                DROP ROLE safe_agent_app;
            END IF;
        END
        $$;
        """
    )
