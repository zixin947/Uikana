"""add_conversation_branch_lineage

Revision ID: 20260714_0005
Revises: 20260713_0004
Create Date: 2026-07-14 00:05:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260714_0005"
down_revision: str | None = "20260713_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("branched_from_conversation_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("branched_from_message_id", sa.Text(), nullable=True),
    )
    op.create_foreign_key(
        "fk_conversations_branched_from_conversation_id",
        "conversations",
        "conversations",
        ["branched_from_conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_conversations_branched_from_message_id",
        "conversations",
        "messages",
        ["branched_from_message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_conversations_branched_from_conversation_id",
        "conversations",
        ["branched_from_conversation_id"],
    )
    op.create_index(
        "ix_conversations_branched_from_message_id",
        "conversations",
        ["branched_from_message_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conversations_branched_from_message_id",
        table_name="conversations",
    )
    op.drop_index(
        "ix_conversations_branched_from_conversation_id",
        table_name="conversations",
    )
    op.drop_constraint(
        "fk_conversations_branched_from_message_id",
        "conversations",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_conversations_branched_from_conversation_id",
        "conversations",
        type_="foreignkey",
    )
    op.drop_column("conversations", "branched_from_message_id")
    op.drop_column("conversations", "branched_from_conversation_id")
