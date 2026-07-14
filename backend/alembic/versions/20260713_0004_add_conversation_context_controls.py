"""add_conversation_context_controls

Revision ID: 20260713_0004
Revises: 20260713_0003
Create Date: 2026-07-13 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260713_0004"
down_revision: str | None = "20260713_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "context_length",
            sa.Text(),
            nullable=False,
            server_default="infinite",
        ),
    )
    op.create_check_constraint(
        "conversations_context_length_check",
        "conversations",
        "context_length in ('0', '5', '10', '15', '20', 'infinite')",
    )
    op.create_table(
        "conversation_context_dividers",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Text(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.Text(),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "conversation_id",
            "message_id",
            name="uq_conversation_context_dividers_message",
        ),
    )
    op.create_index(
        "ix_conversation_context_dividers_conversation",
        "conversation_context_dividers",
        ["conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conversation_context_dividers_conversation",
        table_name="conversation_context_dividers",
    )
    op.drop_table("conversation_context_dividers")
    op.drop_constraint(
        "conversations_context_length_check",
        "conversations",
        type_="check",
    )
    op.drop_column("conversations", "context_length")
