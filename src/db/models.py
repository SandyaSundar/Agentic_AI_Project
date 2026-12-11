"""Database schema models for safe feedback-driven agent improvement."""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


class AgentConfig(Base):
    """Immutable versioned configuration for an agent (no weight retraining)."""

    __tablename__ = "agent_configs"
    __table_args__ = (
        Index(
            "uq_agent_configs_single_active",
            "is_active",
            unique=True,
            postgresql_where=text("is_active IS TRUE"),
        ),
        Index("ix_agent_configs_parent_config_id", "parent_config_id"),
        Index("ix_agent_configs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_tag: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    guardrail_rules: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    tool_policies: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    few_shot_examples: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    parent_config_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    parent_config: Mapped[Optional["AgentConfig"]] = relationship(
        remote_side=[id],
        back_populates="child_configs",
    )
    child_configs: Mapped[list["AgentConfig"]] = relationship(
        back_populates="parent_config",
    )
    executions: Mapped[list["AgentExecution"]] = relationship(
        back_populates="config",
    )


class AgentExecution(Base):
    """Recorded run of an agent under a specific configuration version."""

    __tablename__ = "agent_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('success', 'error', 'blocked')",
            name="ck_agent_executions_status",
        ),
        Index("ix_agent_executions_status_created_at", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    config_id: Mapped[int] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
        index=True,
    )
    user_input: Mapped[str] = mapped_column(Text, nullable=False)
    agent_output: Mapped[str] = mapped_column(Text, nullable=False)
    trace_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="success",
        server_default=text("'success'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    config: Mapped["AgentConfig"] = relationship(back_populates="executions")
    feedback_items: Mapped[list["FeedbackItem"]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
    )


class FeedbackItem(Base):
    """Human or automated feedback attached to an agent execution."""

    __tablename__ = "feedback_items"
    __table_args__ = (
        CheckConstraint(
            "source IN ('human', 'automated_critic', 'safety_monitor')",
            name="ck_feedback_items_source",
        ),
        CheckConstraint(
            "rating IS NULL OR (rating >= 1 AND rating <= 5)",
            name="ck_feedback_items_rating",
        ),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high', 'critical')",
            name="ck_feedback_items_severity",
        ),
        CheckConstraint(
            "status IN ('new', 'triaged', 'addressed', 'dismissed')",
            name="ck_feedback_items_status",
        ),
        Index("ix_feedback_items_status_severity", "status", "severity"),
        Index("ix_feedback_items_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    execution_id: Mapped[int] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="medium",
        server_default=text("'medium'"),
    )
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="new",
        server_default=text("'new'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    execution: Mapped["AgentExecution"] = relationship(back_populates="feedback_items")
    proposal_links: Mapped[list["ProposalFeedbackLink"]] = relationship(
        back_populates="feedback_item",
        cascade="all, delete-orphan",
    )


class ImprovementProposal(Base):
    """Candidate non-retraining change derived from collected feedback."""

    __tablename__ = "improvement_proposals"
    __table_args__ = (
        CheckConstraint(
            "proposal_type IN ('prompt_patch', 'guardrail_addition', 'tool_policy_update', 'example_update')",
            name="ck_improvement_proposals_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'evaluating', 'approved', 'rejected', 'deployed', 'rolled_back')",
            name="ck_improvement_proposals_status",
        ),
        Index("ix_improvement_proposals_status_created_at", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    base_config_id: Mapped[int] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    candidate_config_id: Mapped[int] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    proposal_type: Mapped[str] = mapped_column(String(64), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    base_config: Mapped["AgentConfig"] = relationship(
        foreign_keys=[base_config_id],
    )
    candidate_config: Mapped["AgentConfig"] = relationship(
        foreign_keys=[candidate_config_id],
    )
    feedback_links: Mapped[list["ProposalFeedbackLink"]] = relationship(
        back_populates="proposal",
        cascade="all, delete-orphan",
    )
    safety_evaluations: Mapped[list["SafetyEvaluation"]] = relationship(
        back_populates="proposal",
        cascade="all, delete-orphan",
    )


class ProposalFeedbackLink(Base):
    """Many-to-many link tracking which feedback items motivated a proposal."""

    __tablename__ = "proposal_feedback_links"
    __table_args__ = (
        Index("ix_proposal_feedback_links_feedback_id", "feedback_id"),
    )

    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("improvement_proposals.id", ondelete="CASCADE"),
        primary_key=True,
    )
    feedback_id: Mapped[int] = mapped_column(
        ForeignKey("feedback_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    proposal: Mapped["ImprovementProposal"] = relationship(back_populates="feedback_links")
    feedback_item: Mapped["FeedbackItem"] = relationship(back_populates="proposal_links")


class SafetyEvaluation(Base):
    """Safety and regression gate result for an improvement proposal."""

    __tablename__ = "safety_evaluations"
    __table_args__ = (
        CheckConstraint(
            "score >= 0.0 AND score <= 1.0",
            name="ck_safety_evaluations_score",
        ),
        Index("ix_safety_evaluations_proposal_passed", "proposal_id", "passed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("improvement_proposals.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    suite_name: Mapped[str] = mapped_column(String(120), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    report_details: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    proposal: Mapped["ImprovementProposal"] = relationship(
        back_populates="safety_evaluations",
    )


class DeploymentAuditLog(Base):
    """Immutable audit log of every config deployment and rollback."""

    __tablename__ = "deployment_audit_logs"
    __table_args__ = (
        CheckConstraint(
            "action IN ('initial_deploy', 'promote', 'rollback')",
            name="ck_deployment_audit_logs_action",
        ),
        Index("ix_deployment_audit_logs_to_config_id", "to_config_id"),
        Index("ix_deployment_audit_logs_proposal_id", "proposal_id"),
        Index("ix_deployment_audit_logs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_config_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="RESTRICT"),
        nullable=True,
    )
    to_config_id: Mapped[int] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    proposal_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("improvement_proposals.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    from_config: Mapped[Optional["AgentConfig"]] = relationship(
        foreign_keys=[from_config_id],
    )
    to_config: Mapped["AgentConfig"] = relationship(
        foreign_keys=[to_config_id],
    )
    proposal: Mapped[Optional["ImprovementProposal"]] = relationship()


class User(Base):
    """Application user owning isolated conversations, feedback, and memory."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('standard', 'reviewer', 'admin')",
            name="ck_users_role",
        ),
        Index("ix_users_is_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="standard",
        server_default=text("'standard'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    memories: Mapped[list["AgentMemory"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class Conversation(Base):
    """Isolated conversation session owned by a single user."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_conversations_id_user_id"),
        CheckConstraint(
            "status IN ('active', 'archived', 'closed')",
            name="ck_conversations_status",
        ),
        Index("ix_conversations_user_created_at", "user_id", "created_at"),
        Index("ix_conversations_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    session_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        default="New Conversation",
        server_default=text("'New Conversation'"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped["User"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        overlaps="user",
    )
    feedback_entries: Mapped[list["Feedback"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
    )


class Message(Base):
    """Turn-level message scoped strictly to one conversation and its owning user."""

    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="CASCADE",
            name="fk_messages_conversation_user",
        ),
        CheckConstraint(
            "role IN ('user', 'assistant', 'system')",
            name="ck_messages_role",
        ),
        Index("ix_messages_conversation_created_at", "conversation_id", "created_at"),
        Index("ix_messages_user_created_at", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    config_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="SET NULL"),
        nullable=True,
    )
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    message_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    conversation: Mapped["Conversation"] = relationship(
        back_populates="messages",
        overlaps="user",
    )


class Feedback(Base):
    """User or evaluator feedback tied strictly to a user's conversation."""

    __tablename__ = "feedback"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="CASCADE",
            name="fk_feedback_conversation_user",
        ),
        CheckConstraint(
            "rating >= 1 AND rating <= 5",
            name="ck_feedback_rating",
        ),
        Index("ix_feedback_user_created_at", "user_id", "created_at"),
        Index("ix_feedback_conversation_id", "conversation_id"),
        Index("ix_feedback_message_id", "message_id"),
        Index("ix_feedback_category_resolved", "category", "is_resolved"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id: Mapped[int] = mapped_column(Integer, nullable=False)
    message_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="general",
        server_default=text("'general'"),
    )
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    is_resolved: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    conversation: Mapped["Conversation"] = relationship(
        back_populates="feedback_entries",
    )


class AgentMemory(Base):
    """Isolated agent memory scoped to either a single session or a single user."""

    __tablename__ = "agent_memory"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="CASCADE",
            name="fk_agent_memory_conversation_user",
        ),
        CheckConstraint(
            "scope IN ('session', 'user')",
            name="ck_agent_memory_scope",
        ),
        CheckConstraint(
            "(scope = 'session' AND conversation_id IS NOT NULL) OR (scope = 'user' AND conversation_id IS NULL)",
            name="ck_agent_memory_scope_conversation",
        ),
        CheckConstraint(
            "sensitivity IN ('public', 'private', 'restricted')",
            name="ck_agent_memory_sensitivity",
        ),
        Index(
            "uq_agent_memory_session_key",
            "user_id",
            "conversation_id",
            "memory_key",
            unique=True,
            postgresql_where=text("conversation_id IS NOT NULL"),
        ),
        Index(
            "uq_agent_memory_user_key",
            "user_id",
            "memory_key",
            unique=True,
            postgresql_where=text("conversation_id IS NULL"),
        ),
        Index("ix_agent_memory_user_scope", "user_id", "scope"),
        Index("ix_agent_memory_conversation_id", "conversation_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    scope: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="session",
        server_default=text("'session'"),
    )
    memory_key: Mapped[str] = mapped_column(String(128), nullable=False)
    memory_value: Mapped[str] = mapped_column(Text, nullable=False)
    sensitivity: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="private",
        server_default=text("'private'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped["User"] = relationship(back_populates="memories")


class UpdateHistory(Base):
    """Audit trail of non-retraining updates across prompts, guardrails, and memory."""

    __tablename__ = "update_history"
    __table_args__ = (
        CheckConstraint(
            "update_type IN ('prompt_update', 'guardrail_update', 'memory_update', 'policy_update', 'rollback')",
            name="ck_update_history_type",
        ),
        Index("ix_update_history_user_created_at", "user_id", "created_at"),
        Index("ix_update_history_conversation_id", "conversation_id"),
        Index("ix_update_history_config_id", "config_id"),
        Index("ix_update_history_proposal_id", "proposal_id"),
        Index("ix_update_history_type_created_at", "update_type", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    conversation_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    config_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("agent_configs.id", ondelete="SET NULL"),
        nullable=True,
    )
    proposal_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("improvement_proposals.id", ondelete="SET NULL"),
        nullable=True,
    )
    update_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_component: Mapped[str] = mapped_column(String(120), nullable=False)
    previous_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    new_value: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    applied_by: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
