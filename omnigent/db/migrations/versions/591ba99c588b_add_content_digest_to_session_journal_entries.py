"""Add the content digest to session journal entries.

Revision ID: 591ba99c588b
Revises: 8e1a06fad781

``content_digest`` holds the hex SHA-256 digest of the content the caller asked
for, so a write that reuses an ``idempotency_key`` with different content is
refused instead of silently returning the first entry. It is nullable with no
default, so entries written before this migration keep their content and carry
no digest, and the entries the journal store adds itself carry none either.
Downgrade drops the column with the digests it holds.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "591ba99c588b"
down_revision: str | None = "8e1a06fad781"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    """Add the digest, empty for every entry that already exists."""
    with op.batch_alter_table("session_journal_entries") as batch:
        batch.add_column(sa.Column("content_digest", sa.String(64), nullable=True))


def downgrade() -> None:
    """Drop the digest and every stored digest with it."""
    with op.batch_alter_table("session_journal_entries") as batch:
        batch.drop_column("content_digest")
