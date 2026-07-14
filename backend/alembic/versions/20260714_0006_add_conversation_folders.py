"""add_conversation_folders

Revision ID: 20260714_0006
Revises: 20260714_0005
Create Date: 2026-07-14 00:06:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260714_0006"
down_revision: str | None = "20260714_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversation_folders",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_conversation_folders_updated_at",
        "conversation_folders",
        ["updated_at"],
    )
    op.add_column(
        "conversations",
        sa.Column("folder_id", sa.Text(), nullable=True),
    )
    op.create_foreign_key(
        "fk_conversations_folder_id",
        "conversations",
        "conversation_folders",
        ["folder_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_conversations_folder_id",
        "conversations",
        ["folder_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_conversations_folder_id", table_name="conversations")
    op.drop_constraint(
        "fk_conversations_folder_id",
        "conversations",
        type_="foreignkey",
    )
    op.drop_column("conversations", "folder_id")
    op.drop_index(
        "ix_conversation_folders_updated_at",
        table_name="conversation_folders",
    )
    op.drop_table("conversation_folders")
