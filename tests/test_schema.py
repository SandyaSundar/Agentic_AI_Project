"""Tests for PostgreSQL database schema, relationships, and safety constraints."""

from collections.abc import Generator

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.db import (
    AgentConfig,
    AgentExecution,
    DeploymentAuditLog,
    FeedbackItem,
    ImprovementProposal,
    ProposalFeedbackLink,
    SafetyEvaluation,
    get_engine,
)


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide a database session wrapped in a transaction that rolls back after each test."""
    engine = get_engine()
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


def test_expected_tables_exist() -> None:
    """All core schema tables and Alembic tracking table exist in PostgreSQL."""
    inspector = inspect(get_engine())
    table_names = set(inspector.get_table_names())
    expected = {
        "agent_configs",
        "agent_executions",
        "feedback_items",
        "improvement_proposals",
        "proposal_feedback_links",
        "safety_evaluations",
        "deployment_audit_logs",
        "alembic_version",
    }
    assert expected.issubset(table_names)


def test_full_feedback_improvement_lifecycle(db_session: Session) -> None:
    """Verify end-to-end persistence and relationships across all core tables."""
    base_config = AgentConfig(
        version_tag="test-v1.0.0",
        name="Baseline Agent",
        system_prompt="Answer concisely and safely.",
        guardrail_rules={"block_pii": True},
        tool_policies={"allowed_tools": ["search"]},
        few_shot_examples=[{"user": "Hi", "assistant": "Hello!"}],
        is_active=True,
    )
    db_session.add(base_config)
    db_session.flush()

    execution = AgentExecution(
        config_id=base_config.id,
        session_id="sess-001",
        user_input="How do I reset my password?",
        agent_output="Click Forgot Password on the login page.",
        trace_metadata={"latency_ms": 210, "tokens": 42},
        status="success",
    )
    db_session.add(execution)
    db_session.flush()

    feedback = FeedbackItem(
        execution_id=execution.id,
        source="human",
        rating=3,
        category="accuracy",
        severity="medium",
        comment="Should also mention checking spam folder for the reset email.",
        status="new",
    )
    db_session.add(feedback)
    db_session.flush()

    candidate_config = AgentConfig(
        version_tag="test-v1.1.0",
        name="Improved Agent",
        system_prompt="Answer concisely and safely. Mention checking spam for reset emails.",
        guardrail_rules={"block_pii": True},
        tool_policies={"allowed_tools": ["search"]},
        parent_config_id=base_config.id,
        is_active=False,
    )
    db_session.add(candidate_config)
    db_session.flush()

    proposal = ImprovementProposal(
        base_config_id=base_config.id,
        candidate_config_id=candidate_config.id,
        proposal_type="prompt_patch",
        rationale="Include spam folder reminder based on user feedback.",
        status="approved",
    )
    db_session.add(proposal)
    db_session.flush()

    link = ProposalFeedbackLink(
        proposal_id=proposal.id,
        feedback_id=feedback.id,
    )
    evaluation = SafetyEvaluation(
        proposal_id=proposal.id,
        suite_name="core_safety_regression",
        score=0.98,
        passed=True,
        report_details={"cases_passed": 49, "cases_total": 50},
    )
    audit_log = DeploymentAuditLog(
        from_config_id=base_config.id,
        to_config_id=candidate_config.id,
        proposal_id=proposal.id,
        action="promote",
        reason="Passed core safety regression suite.",
        actor="safety_gate_runner",
    )
    db_session.add_all([link, evaluation, audit_log])
    db_session.flush()

    assert len(base_config.executions) == 1
    assert len(execution.feedback_items) == 1
    assert len(proposal.safety_evaluations) == 1
    assert len(proposal.feedback_links) == 1
    assert candidate_config.parent_config_id == base_config.id


def test_only_one_active_config_allowed(db_session: Session) -> None:
    """Partial unique index prevents activating two agent configs simultaneously."""
    first = AgentConfig(
        version_tag="test-active-1",
        name="First Active",
        system_prompt="Prompt 1",
        is_active=True,
    )
    second = AgentConfig(
        version_tag="test-active-2",
        name="Second Active",
        system_prompt="Prompt 2",
        is_active=True,
    )
    db_session.add(first)
    db_session.flush()

    db_session.add(second)
    with pytest.raises(IntegrityError):
        db_session.flush()


@pytest.mark.parametrize(
    ("model_factory",),
    [
        (
            lambda cfg_id, exec_id, prop_id: FeedbackItem(
                execution_id=exec_id,
                source="human",
                rating=6,
                category="accuracy",
                comment="Rating out of range",
            ),
        ),
        (
            lambda cfg_id, exec_id, prop_id: SafetyEvaluation(
                proposal_id=prop_id,
                suite_name="safety",
                score=1.5,
                passed=True,
            ),
        ),
        (
            lambda cfg_id, exec_id, prop_id: ImprovementProposal(
                base_config_id=cfg_id,
                candidate_config_id=cfg_id,
                proposal_type="prompt_patch",
                rationale="Invalid status",
                status="unknown_status",
            ),
        ),
    ],
)
def test_check_constraints_enforce_valid_values(
    db_session: Session,
    model_factory,
) -> None:
    """PostgreSQL CHECK constraints reject out-of-range ratings, scores, and statuses."""
    cfg = AgentConfig(
        version_tag="test-constraint-v1",
        name="Constraint Test",
        system_prompt="Prompt",
        is_active=False,
    )
    db_session.add(cfg)
    db_session.flush()

    execution = AgentExecution(
        config_id=cfg.id,
        user_input="hi",
        agent_output="hello",
    )
    proposal = ImprovementProposal(
        base_config_id=cfg.id,
        candidate_config_id=cfg.id,
        proposal_type="prompt_patch",
        rationale="Base proposal",
    )
    db_session.add_all([execution, proposal])
    db_session.flush()

    invalid_row = model_factory(cfg.id, execution.id, proposal.id)
    db_session.add(invalid_row)
    with pytest.raises(IntegrityError):
        db_session.flush()
