"""Tests for :meth:`HostStore.get_join_projection` (one-host join projection).

Covers the read-side answer to "for ONE host of ONE workspace, which
identities belong together": the host row joined with the conversation
metadata of the same workspace and host.
"""

from __future__ import annotations

import uuid

import pytest

from omnigent.db.db_models import current_workspace_id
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


def test_host_with_two_sessions_one_without_runner(
    host_store: HostStore, db_uri: str
) -> None:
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
