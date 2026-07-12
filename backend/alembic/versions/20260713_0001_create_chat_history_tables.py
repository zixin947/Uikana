"""create_chat_history_tables

Revision ID: 20260713_0001
Revises:
Create Date: 2026-07-13 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260713_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Text(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "role in ('system', 'user', 'assistant')",
            name="messages_role_check",
        ),
        sa.UniqueConstraint(
            "conversation_id",
            "sort_order",
            name="uq_messages_sort_order",
        ),
    )
    op.create_index(
        "ix_messages_conversation_sort_order",
        "messages",
        ["conversation_id", "sort_order"],
    )
    op.create_table(
        "message_attachments",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "message_id",
            sa.Text(),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("size >= 0", name="message_attachments_size_check"),
        sa.UniqueConstraint(
            "message_id",
            "sort_order",
            name="uq_message_attachments_sort_order",
        ),
    )
    op.create_index(
        "ix_message_attachments_message_sort_order",
        "message_attachments",
        ["message_id", "sort_order"],
    )
    op.create_table(
        "desktop_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column(
            "active_conversation_id",
            sa.Text(),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("legacy_chat_data_imported_at", sa.DateTime(timezone=True)),
        sa.Column("legacy_chat_data_import_hash", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="desktop_state_singleton_check"),
    )


def downgrade() -> None:
    op.drop_table("desktop_state")
    op.drop_index(
        "ix_message_attachments_message_sort_order",
        table_name="message_attachments",
    )
    op.drop_table("message_attachments")
    op.drop_index("ix_messages_conversation_sort_order", table_name="messages")
    op.drop_table("messages")
    op.drop_table("conversations")
