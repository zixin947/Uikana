"""remove_attachment_original_path

Revision ID: 20260713_0003
Revises: 20260713_0002
Create Date: 2026-07-13 09:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260713_0003"
down_revision: str | None = "20260713_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("attachments", "original_path")


def downgrade() -> None:
    op.add_column(
        "attachments",
        sa.Column(
            "original_path",
            sa.Text(),
            nullable=False,
            server_default="",
        ),
    )
    op.alter_column("attachments", "original_path", server_default=None)
