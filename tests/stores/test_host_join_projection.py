"""Tests for :meth:`HostStore.get_join_projection` (one-host join projection).

Covers the read-side answer to "for ONE host of ONE workspace, which
identities belong together": the host row joined with the conversation
metadata of the same workspace and host.
"""

from __future__ import annotations

import dataclasses
import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from omnigent.db.db_models import (
    SqlConversation,
    SqlHost,
    current_workspace_id,
    workspace_scope,
)
from omnigent.db.utils import get_or_create_engine, now_epoch
from omnigent.stores.conversation_store.sqlalchemy_store import SqlAlchemyConversationStore
from omnigent.stores.host_store import HostJoinProjection, HostJoinSession, HostStore


@pytest.fixture()
def host_store(db_uri: str) -> HostStore:
    """
    Host store backed by the per-test SQLite database.

    :param db_uri: SQLite URI from the shared ``db_uri`` fixture.
    :returns: A :class:`HostStore` instance.
    """
    return HostStore(db_uri)


def test_host_with_two_sessions_one_without_runner(host_store: HostStore, db_uri: str) -> None:
    """A host with two sessions, one without a runner, projects both.

    The projection carries the host identity plus both sessions; the
    unbound session keeps ``runner_id=None`` rather than leaking a
    guess, and ids come back in the store's text form.
    """
    host_id = uuid.uuid4().hex
    host_store.upsert_on_connect(host_id, "laptop", "alice@example.com")
    conversations = SqlAlchemyConversationStore(db_uri, None)
    with_runner = conversations.create_conversation(
        host_id=host_id, workspace="/work", runner_id="runner_abc123"
    )
    without_runner = conversations.create_conversation(host_id=host_id, workspace="/work")

    projection = host_store.get_join_projection(host_id)

    assert isinstance(projection, HostJoinProjection)
    assert projection.workspace_id == current_workspace_id()
    assert projection.host_id == host_id
    assert projection.user_id == "alice@example.com"
    assert projection.name == "laptop"
    sessions = {session.conversation_id: session for session in projection.sessions}
    assert set(sessions) == {with_runner.id, without_runner.id}
    assert sessions[with_runner.id].runner_id == "runner_abc123"
    assert sessions[with_runner.id].external_session_id is None
    assert sessions[without_runner.id].runner_id is None
    assert all(isinstance(session, HostJoinSession) for session in projection.sessions)


def test_unknown_host_gives_none(host_store: HostStore) -> None:
    """A host_id with no row in the current workspace projects to None."""
    assert host_store.get_join_projection(uuid.uuid4().hex) is None


def test_same_host_id_in_two_workspaces(host_store: HostStore, db_uri: str) -> None:
    """The same host_id registered in two workspaces: each sees only its own."""
    host_id = uuid.uuid4().hex
    workspace_id = current_workspace_id()
    other_workspace_id = workspace_id + 1
    with workspace_scope(other_workspace_id):
        host_store.upsert_on_connect(host_id, "remote-laptop", "bob@example.com")
    host_store.upsert_on_connect(host_id, "laptop", "alice@example.com")
    conversations = SqlAlchemyConversationStore(db_uri, None)
    with_runner = conversations.create_conversation(
        host_id=host_id, workspace="/work", runner_id="runner_abc123"
    )
    with workspace_scope(other_workspace_id):
        other = SqlAlchemyConversationStore(db_uri, None).create_conversation(
            host_id=host_id, workspace="/elsewhere"
        )

    mine = host_store.get_join_projection(host_id)
    assert mine is not None
    assert mine.workspace_id == workspace_id
    assert mine.user_id == "alice@example.com"
    assert mine.name == "laptop"
    assert {session.conversation_id for session in mine.sessions} == {with_runner.id}

    with workspace_scope(other_workspace_id):
        theirs = host_store.get_join_projection(host_id)
    assert theirs is not None
    assert theirs.workspace_id == other_workspace_id
    assert theirs.user_id == "bob@example.com"
    assert theirs.name == "remote-laptop"
    assert {session.conversation_id for session in theirs.sessions} == {other.id}


def test_deleted_host_gives_none(host_store: HostStore, db_uri: str) -> None:
    """A host row with deleted_at set projects to None, row still present."""
    host_id = uuid.uuid4().hex
    host_store.upsert_on_connect(host_id, "laptop", "alice@example.com")
    conversations = SqlAlchemyConversationStore(db_uri, None)
    conversations.create_conversation(host_id=host_id, workspace="/work")
    engine = get_or_create_engine(db_uri)
    with engine.begin() as connection:
        connection.execute(
            update(SqlHost)
            .where(SqlHost.workspace_id == current_workspace_id(), SqlHost.host_id == host_id)
            .values(deleted_at=now_epoch())
        )
    with Session(engine) as session:
        row = session.get(SqlHost, (current_workspace_id(), host_id))
        assert row is not None and row.deleted_at is not None

    assert host_store.get_join_projection(host_id) is None


def test_session_of_other_host_with_same_runner_id(host_store: HostStore, db_uri: str) -> None:
    """A session of another host sharing the runner_id stays out of the answer."""
    host_id = uuid.uuid4().hex
    other_host_id = uuid.uuid4().hex
    host_store.upsert_on_connect(host_id, "laptop", "alice@example.com")
    host_store.upsert_on_connect(other_host_id, "desktop", "alice@example.com")
    conversations = SqlAlchemyConversationStore(db_uri, None)
    own = conversations.create_conversation(
        host_id=host_id, workspace="/work", runner_id="runner_abc123"
    )
    foreign = conversations.create_conversation(
        host_id=other_host_id, workspace="/work", runner_id="runner_abc123"
    )

    projection = host_store.get_join_projection(host_id)

    assert projection is not None
    assert [session.conversation_id for session in projection.sessions] == [own.id]
    assert foreign.id not in {session.conversation_id for session in projection.sessions}


def test_limit_caps_and_orders_sessions(host_store: HostStore, db_uri: str) -> None:
    """limit caps the newest-first list; limit 0 and 1001 raise ValueError."""
    host_id = uuid.uuid4().hex
    host_store.upsert_on_connect(host_id, "laptop", "alice@example.com")
    conversations = SqlAlchemyConversationStore(db_uri, None)
    older = conversations.create_conversation(host_id=host_id, workspace="/work")
    engine = get_or_create_engine(db_uri)
    with engine.begin() as connection:
        connection.execute(
            update(SqlConversation)
            .where(
                SqlConversation.id == older.id,
                SqlConversation.workspace_id == current_workspace_id(),
            )
            .values(updated_at=now_epoch() - 3600)
        )
    newest = conversations.create_conversation(
        host_id=host_id, workspace="/work", runner_id="runner_abc123"
    )

    assert [
        session.conversation_id for session in host_store.get_join_projection(host_id).sessions
    ] == [newest.id, older.id]
    limited = host_store.get_join_projection(host_id, limit=1)
    assert [session.conversation_id for session in limited.sessions] == [newest.id]
    with pytest.raises(ValueError):
        host_store.get_join_projection(host_id, limit=0)
    with pytest.raises(ValueError):
        host_store.get_join_projection(host_id, limit=1001)


@pytest.mark.parametrize("limit", [True, False, 1.0, 1.5, "2", None])
def test_limit_rejects_bool_and_non_int(host_store: HostStore, limit: object) -> None:
    """Anything but a plain int is a ValueError, before a statement runs."""
    with pytest.raises(ValueError):
        host_store.get_join_projection(uuid.uuid4().hex, limit=limit)  # type: ignore[arg-type]


def test_projection_fields_are_exactly_named(host_store: HostStore, db_uri: str) -> None:
    """The projection exposes exactly the named fields; nothing sensitive is a member."""
    host_id = uuid.uuid4().hex
    host_store.upsert_on_connect(host_id, "laptop", "alice@example.com")
    conversations = SqlAlchemyConversationStore(db_uri, None)
    conversations.create_conversation(host_id=host_id, workspace="/work")
    projection = host_store.get_join_projection(host_id)

    assert projection is not None
    assert {field.name for field in dataclasses.fields(projection)} == {
        "workspace_id",
        "host_id",
        "user_id",
        "name",
        "sessions",
    }
    assert [
        field.name
        for field in dataclasses.fields(projection)
        if "token" in field.name.lower() or "secret" in field.name.lower()
    ] == []
    assert len(projection.sessions) == 1
    session = projection.sessions[0]
    assert {field.name for field in dataclasses.fields(session)} == {
        "conversation_id",
        "runner_id",
        "external_session_id",
    }
    assert [
        field.name
        for field in dataclasses.fields(session)
        if "token" in field.name.lower() or "secret" in field.name.lower()
    ] == []
