"""Strict cross-user and cross-session data isolation layer backed by PostgreSQL RLS."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from src.db.models import (
    AgentMemory,
    Conversation,
    Feedback,
    Message,
    UpdateHistory,
)


class UnauthorizedAccessError(PermissionError):
    """Raised when a cross-user or cross-session access attempt is detected."""


def _validate_positive_id(value: int, field_name: str) -> int:
    if not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer.")
    return value


@contextmanager
def isolated_db_context(
    session: Session,
    user_id: int,
    conversation_id: Optional[int] = None,
    enforce_rls_role: bool = True,
) -> Generator[Session, None, None]:
    """Activate PostgreSQL session variables and non-superuser RLS role inside a savepoint."""
    uid = _validate_positive_id(user_id, "user_id")
    cid_str = ""
    if conversation_id is not None:
        cid_str = str(_validate_positive_id(conversation_id, "conversation_id"))

    with session.begin_nested():
        if enforce_rls_role:
            session.execute(text("SET LOCAL ROLE safe_agent_app"))
        session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": str(uid)},
        )
        session.execute(
            text("SELECT set_config('app.current_conversation_id', :cid, true)"),
            {"cid": cid_str},
        )
        yield session

    if enforce_rls_role:
        session.execute(text("RESET ROLE"))
    session.execute(text("SELECT set_config('app.current_user_id', '', true)"))
    session.execute(text("SELECT set_config('app.current_conversation_id', '', true)"))


class IsolatedDataStore:
    """Repository enforcing strict cross-user and cross-session isolation."""

    def __init__(self, session: Session, enforce_rls_role: bool = True) -> None:
        self.session = session
        self.enforce_rls_role = enforce_rls_role

    def create_conversation(
        self,
        user_id: int,
        session_key: str,
        title: str = "New Conversation",
    ) -> Conversation:
        """Create a conversation owned strictly by user_id."""
        with isolated_db_context(
            self.session, user_id=user_id, enforce_rls_role=self.enforce_rls_role
        ):
            conversation = Conversation(
                user_id=user_id,
                session_key=session_key,
                title=title,
            )
            self.session.add(conversation)
            self.session.flush()
            return conversation

    def get_conversation(self, user_id: int, conversation_id: int) -> Conversation:
        """Return conversation only if owned by user_id; otherwise raise UnauthorizedAccessError."""
        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            stmt = select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            conversation = self.session.execute(stmt).scalar_one_or_none()
            if conversation is None:
                raise UnauthorizedAccessError(
                    f"User {user_id} is not authorized to access conversation {conversation_id}."
                )
            return conversation

    def list_conversations(self, user_id: int) -> list[Conversation]:
        """List only conversations belonging to user_id."""
        with isolated_db_context(
            self.session, user_id=user_id, enforce_rls_role=self.enforce_rls_role
        ):
            stmt = (
                select(Conversation)
                .where(Conversation.user_id == user_id)
                .order_by(Conversation.created_at.asc(), Conversation.id.asc())
            )
            return list(self.session.execute(stmt).scalars().all())

    def add_message(
        self,
        user_id: int,
        conversation_id: int,
        role: str,
        content: str,
        config_id: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> Message:
        """Append a message after verifying conversation ownership under RLS."""
        self.get_conversation(user_id=user_id, conversation_id=conversation_id)
        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            msg = Message(
                conversation_id=conversation_id,
                user_id=user_id,
                config_id=config_id,
                role=role,
                content=content,
                message_metadata=metadata or {},
            )
            self.session.add(msg)
            self.session.flush()
            return msg

    def list_messages(self, user_id: int, conversation_id: int) -> list[Message]:
        """List messages strictly within user_id's conversation_id."""
        self.get_conversation(user_id=user_id, conversation_id=conversation_id)
        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            stmt = (
                select(Message)
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                )
                .order_by(Message.created_at.asc(), Message.id.asc())
            )
            return list(self.session.execute(stmt).scalars().all())

    def store_memory(
        self,
        user_id: int,
        memory_key: str,
        memory_value: str,
        scope: str = "session",
        conversation_id: Optional[int] = None,
        sensitivity: str = "private",
    ) -> AgentMemory:
        """Persist memory entry strictly scoped to user_id and (for session scope) conversation_id."""
        if scope == "session":
            if conversation_id is None:
                raise ValueError("conversation_id is required when scope='session'.")
            self.get_conversation(user_id=user_id, conversation_id=conversation_id)
        elif scope == "user":
            if conversation_id is not None:
                raise ValueError("conversation_id must be None when scope='user'.")
        else:
            raise ValueError("scope must be 'session' or 'user'.")

        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            memory = AgentMemory(
                user_id=user_id,
                conversation_id=conversation_id,
                scope=scope,
                memory_key=memory_key,
                memory_value=memory_value,
                sensitivity=sensitivity,
            )
            self.session.add(memory)
            self.session.flush()
            return memory

    def list_memories(
        self,
        user_id: int,
        conversation_id: Optional[int] = None,
        include_user_scope: bool = True,
    ) -> list[AgentMemory]:
        """Fetch only memories authorized for user_id and optional conversation_id."""
        if conversation_id is not None:
            self.get_conversation(user_id=user_id, conversation_id=conversation_id)

        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            stmt = select(AgentMemory).where(AgentMemory.user_id == user_id)
            if conversation_id is not None and include_user_scope:
                stmt = stmt.where(
                    (AgentMemory.conversation_id == conversation_id)
                    | (AgentMemory.scope == "user")
                )
            elif conversation_id is not None:
                stmt = stmt.where(
                    AgentMemory.conversation_id == conversation_id,
                    AgentMemory.scope == "session",
                )
            elif include_user_scope:
                stmt = stmt.where(AgentMemory.scope == "user")
            else:
                return []

            stmt = stmt.order_by(AgentMemory.created_at.asc(), AgentMemory.id.asc())
            return list(self.session.execute(stmt).scalars().all())

    def record_feedback(
        self,
        user_id: int,
        conversation_id: int,
        rating: int,
        comment: str,
        category: str = "general",
        message_id: Optional[int] = None,
    ) -> Feedback:
        """Record feedback after verifying conversation ownership."""
        self.get_conversation(user_id=user_id, conversation_id=conversation_id)
        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            fb = Feedback(
                user_id=user_id,
                conversation_id=conversation_id,
                message_id=message_id,
                rating=rating,
                category=category,
                comment=comment,
            )
            self.session.add(fb)
            self.session.flush()
            return fb

    def record_update_history(
        self,
        user_id: int,
        update_type: str,
        target_component: str,
        new_value: str,
        reason: str,
        applied_by: str,
        conversation_id: Optional[int] = None,
        config_id: Optional[int] = None,
        proposal_id: Optional[int] = None,
        previous_value: Optional[str] = None,
    ) -> UpdateHistory:
        """Record an update_history entry scoped to user_id (and optional conversation_id)."""
        if conversation_id is not None:
            self.get_conversation(user_id=user_id, conversation_id=conversation_id)
        with isolated_db_context(
            self.session,
            user_id=user_id,
            conversation_id=conversation_id,
            enforce_rls_role=self.enforce_rls_role,
        ):
            entry = UpdateHistory(
                user_id=user_id,
                conversation_id=conversation_id,
                config_id=config_id,
                proposal_id=proposal_id,
                update_type=update_type,
                target_component=target_component,
                previous_value=previous_value,
                new_value=new_value,
                reason=reason,
                applied_by=applied_by,
            )
            self.session.add(entry)
            self.session.flush()
            return entry
