"""Tests verifying all 13 tables, required indexes, and zero duplicate indexes."""

from sqlalchemy import inspect

from src.db import get_engine


def test_all_existing_and_new_tables_present() -> None:
    """Confirm original 7 tables plus the 6 isolation/user tables exist in PostgreSQL."""
    inspector = inspect(get_engine())
    tables = set(inspector.get_table_names())
    expected = {
        # Existing 7 tables (preserved)
        "agent_configs",
        "agent_executions",
        "feedback_items",
        "improvement_proposals",
        "proposal_feedback_links",
        "safety_evaluations",
        "deployment_audit_logs",
        # 6 required tables
        "users",
        "conversations",
        "messages",
        "feedback",
        "agent_memory",
        "update_history",
        # Alembic metadata
        "alembic_version",
    }
    assert expected.issubset(tables)


def test_required_indexes_exist_on_tables() -> None:
    """Verify frequently queried columns have explicit indexes."""
    inspector = inspect(get_engine())

    expected_indexes = {
        "agent_configs": {
            "uq_agent_configs_single_active",
            "ix_agent_configs_parent_config_id",
            "ix_agent_configs_created_at",
        },
        "agent_executions": {
            "ix_agent_executions_config_id",
            "ix_agent_executions_session_id",
            "ix_agent_executions_status_created_at",
        },
        "feedback_items": {
            "ix_feedback_items_execution_id",
            "ix_feedback_items_status_severity",
            "ix_feedback_items_created_at",
        },
        "improvement_proposals": {
            "ix_improvement_proposals_base_config_id",
            "ix_improvement_proposals_candidate_config_id",
            "ix_improvement_proposals_status_created_at",
        },
        "proposal_feedback_links": {"ix_proposal_feedback_links_feedback_id"},
        "safety_evaluations": {
            "ix_safety_evaluations_proposal_id",
            "ix_safety_evaluations_proposal_passed",
        },
        "deployment_audit_logs": {
            "ix_deployment_audit_logs_to_config_id",
            "ix_deployment_audit_logs_proposal_id",
            "ix_deployment_audit_logs_created_at",
        },
        "users": {"ix_users_is_active"},
        "conversations": {
            "ix_conversations_user_created_at",
            "ix_conversations_user_status",
        },
        "messages": {
            "ix_messages_conversation_created_at",
            "ix_messages_user_created_at",
        },
        "feedback": {
            "ix_feedback_user_created_at",
            "ix_feedback_conversation_id",
            "ix_feedback_message_id",
            "ix_feedback_category_resolved",
        },
        "agent_memory": {
            "ix_agent_memory_user_scope",
            "ix_agent_memory_conversation_id",
            "uq_agent_memory_session_key",
            "uq_agent_memory_user_key",
        },
        "update_history": {
            "ix_update_history_user_created_at",
            "ix_update_history_conversation_id",
            "ix_update_history_config_id",
            "ix_update_history_proposal_id",
            "ix_update_history_type_created_at",
        },
    }

    for table_name, required in expected_indexes.items():
        actual = {idx["name"] for idx in inspector.get_indexes(table_name)}
        missing = required - actual
        assert not missing, f"Missing indexes on {table_name}: {missing}"


def test_no_duplicate_indexes_exist() -> None:
    """Ensure no table defines two indexes with identical column, uniqueness, and filter."""
    inspector = inspect(get_engine())
    for table_name in inspector.get_table_names():
        seen_signatures: dict[tuple, str] = {}
        for idx in inspector.get_indexes(table_name):
            where_clause = idx.get("dialect_options", {}).get("postgresql_where")
            signature = (
                tuple(idx["column_names"]),
                bool(idx["unique"]),
                str(where_clause),
            )
            assert signature not in seen_signatures, (
                f"Duplicate index on {table_name}: {idx['name']} duplicates {seen_signatures[signature]}"
            )
            seen_signatures[signature] = idx["name"]
