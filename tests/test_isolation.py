"""Tests for strict cross-user, cross-session, and PostgreSQL RLS isolation."""

from collections.abc import Generator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from src.db import (
    AgentMemory,
    IsolatedDataStore,
    Message,
    UnauthorizedAccessError,
    User,
    get_engine,
)


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide an isolated database session that rolls back after each test."""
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


def _create_two_users_with_sessions(session: Session) -> dict:
    alice = User(username="iso_alice", email="iso_alice@example.com")
    bob = User(username="iso_bob", email="iso_bob@example.com")
    session.add_all([alice, bob])
    session.flush()

    store = IsolatedDataStore(session=session, enforce_rls_role=True)
    alice_s1 = store.create_conversation(alice.id, "iso-alice-s1", "Alice Session 1")
    alice_s2 = store.create_conversation(alice.id, "iso-alice-s2", "Alice Session 2")
    bob_s1 = store.create_conversation(bob.id, "iso-bob-s1", "Bob Session 1")

    store.add_message(alice.id, alice_s1.id, "user", "Alice secret in Session 1")
    store.add_message(alice.id, alice_s2.id, "user", "Alice fresh Session 2")
    store.add_message(bob.id, bob_s1.id, "user", "Bob own message")

    store.store_memory(
        user_id=alice.id,
        memory_key="user_pref",
        memory_value="dark_mode",
        scope="user",
    )
    store.store_memory(
        user_id=alice.id,
        memory_key="ephemeral_token",
        memory_value="SESSION1-ONLY-XYZ",
        scope="session",
        conversation_id=alice_s1.id,
        sensitivity="restricted",
    )
    store.store_memory(
        user_id=alice.id,
        memory_key="ephemeral_token",
        memory_value="SESSION2-ONLY-123",
        scope="session",
        conversation_id=alice_s2.id,
    )
    store.store_memory(
        user_id=bob.id,
        memory_key="bob_pref",
        memory_value="light_mode",
        scope="user",
    )
    store.record_feedback(alice.id, alice_s1.id, 5, "Great answer")
    store.record_update_history(
        user_id=alice.id,
        conversation_id=alice_s1.id,
        update_type="memory_update",
        target_component="agent_memory.ephemeral_token",
        new_value="SESSION1-ONLY-XYZ",
        reason="Session 1 test",
        applied_by="test_suite",
    )

    return {
        "store": store,
        "alice": alice,
        "bob": bob,
        "alice_s1": alice_s1,
        "alice_s2": alice_s2,
        "bob_s1": bob_s1,
    }


def test_cross_user_access_blocked_by_isolation_layer(db_session: Session) -> None:
    """Bob cannot read, write, or attach feedback to Alice's conversations or memories."""
    fx = _create_two_users_with_sessions(db_session)
    store: IsolatedDataStore = fx["store"]
    alice = fx["alice"]
    bob = fx["bob"]
    alice_s1 = fx["alice_s1"]

    with pytest.raises(UnauthorizedAccessError):
        store.get_conversation(user_id=bob.id, conversation_id=alice_s1.id)

    with pytest.raises(UnauthorizedAccessError):
        store.list_messages(user_id=bob.id, conversation_id=alice_s1.id)

    with pytest.raises(UnauthorizedAccessError):
        store.add_message(
            user_id=bob.id,
            conversation_id=alice_s1.id,
            role="user",
            content="Unauthorized cross-user write",
        )

    with pytest.raises(UnauthorizedAccessError):
        store.record_feedback(
            user_id=bob.id,
            conversation_id=alice_s1.id,
            rating=1,
            comment="Unauthorized feedback",
        )

    bob_convos = store.list_conversations(user_id=bob.id)
    assert all(c.user_id == bob.id for c in bob_convos)
    assert alice_s1.id not in {c.id for c in bob_convos}

    bob_memories = store.list_memories(user_id=bob.id, conversation_id=fx["bob_s1"].id)
    assert all(m.user_id == bob.id for m in bob_memories)
    assert "SESSION1-ONLY-XYZ" not in {m.memory_value for m in bob_memories}
    assert "dark_mode" not in {m.memory_value for m in bob_memories}


def test_cross_session_isolation_for_same_user(db_session: Session) -> None:
    """Alice in Session 2 cannot see Session 1's session-scoped memory or messages."""
    fx = _create_two_users_with_sessions(db_session)
    store: IsolatedDataStore = fx["store"]
    alice = fx["alice"]
    alice_s2 = fx["alice_s2"]

    s2_messages = store.list_messages(user_id=alice.id, conversation_id=alice_s2.id)
    assert len(s2_messages) == 1
    assert s2_messages[0].content == "Alice fresh Session 2"

    s2_memories = store.list_memories(
        user_id=alice.id,
        conversation_id=alice_s2.id,
        include_user_scope=True,
    )
    values = {m.memory_value for m in s2_memories}
    assert "SESSION2-ONLY-123" in values
    assert "dark_mode" in values
    assert "SESSION1-ONLY-XYZ" not in values


def test_postgresql_rls_enforces_isolation_at_database_engine_level(
    db_session: Session,
) -> None:
    """Direct SQL queries under safe_agent_app role cannot bypass RLS boundaries."""
    fx = _create_two_users_with_sessions(db_session)
    alice = fx["alice"]
    bob = fx["bob"]
    alice_s2 = fx["alice_s2"]

    # 1. Fail-closed: with NO app.current_user_id set, 0 rows are visible
    with db_session.begin_nested():
        db_session.execute(text("SET LOCAL ROLE safe_agent_app"))
        db_session.execute(text("SELECT set_config('app.current_user_id', '', true)"))
        db_session.execute(text("SELECT set_config('app.current_conversation_id', '', true)"))
        assert db_session.execute(text("SELECT count(*) FROM conversations")).scalar() == 0
        assert db_session.execute(text("SELECT count(*) FROM messages")).scalar() == 0
        assert db_session.execute(text("SELECT count(*) FROM agent_memory")).scalar() == 0

    # 2. Bob attempting direct SQL query against Alice's user_id sees 0 rows
    with db_session.begin_nested():
        db_session.execute(text("SET LOCAL ROLE safe_agent_app"))
        db_session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": str(bob.id)},
        )
        db_session.execute(text("SELECT set_config('app.current_conversation_id', '', true)"))
        alice_rows = db_session.execute(
            text("SELECT count(*) FROM messages WHERE user_id = :aid"),
            {"aid": alice.id},
        ).scalar()
        assert alice_rows == 0

    # Bob attempting direct SQL INSERT into Alice's conversation violates RLS WITH CHECK
    with pytest.raises(ProgrammingError):
        with db_session.begin_nested():
            db_session.execute(text("SET LOCAL ROLE safe_agent_app"))
            db_session.execute(
                text("SELECT set_config('app.current_user_id', :uid, true)"),
                {"uid": str(bob.id)},
            )
            db_session.execute(text("SELECT set_config('app.current_conversation_id', '', true)"))
            db_session.execute(
                text(
                    "INSERT INTO messages (conversation_id, user_id, role, content) "
                    "VALUES (:cid, :uid, 'user', 'Bypass attempt')"
                ),
                {"cid": fx["alice_s1"].id, "uid": alice.id},
            )

    # 3. Alice scoped to Session 2 via RLS sees 0 Session-1-only memory rows in raw SQL
    with db_session.begin_nested():
        db_session.execute(text("SET LOCAL ROLE safe_agent_app"))
        db_session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": str(alice.id)},
        )
        db_session.execute(
            text("SELECT set_config('app.current_conversation_id', :cid, true)"),
            {"cid": str(alice_s2.id)},
        )
        leaked = db_session.execute(
            text("SELECT count(*) FROM agent_memory WHERE memory_value = 'SESSION1-ONLY-XYZ'")
        ).scalar()
        assert leaked == 0


def test_composite_fk_and_scope_constraints_reject_mismatched_owners(
    db_session: Session,
) -> None:
    """Even without RLS, DB constraints block mismatched user_id/conversation_id or invalid scopes."""
    fx = _create_two_users_with_sessions(db_session)
    bob = fx["bob"]
    alice_s1 = fx["alice_s1"]

    with db_session.begin_nested():
        db_session.add(
            Message(
                conversation_id=alice_s1.id,
                user_id=bob.id,
                role="user",
                content="Mismatched owner FK test",
            )
        )
        with pytest.raises(IntegrityError):
            db_session.flush()

    with db_session.begin_nested():
        db_session.add(
            AgentMemory(
                user_id=bob.id,
                conversation_id=None,
                scope="session",
                memory_key="invalid_scope",
                memory_value="bad",
            )
        )
        with pytest.raises(IntegrityError):
            db_session.flush()
