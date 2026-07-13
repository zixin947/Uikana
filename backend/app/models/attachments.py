from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Table,
    Text,
    Uuid,
)

from app.models.chat_history import metadata

# 上传文件正文快照，用于 chat stream attachmentIds 引用。
# 它不同于历史展示快照 message_attachments。
attachments = Table(
    "attachments",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column(
        "conversation_id",
        Text,
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("original_path", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("mime_type", Text, nullable=False),
    Column("content_text", Text, nullable=True),
    Column("content_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(
        "size > 0 and size <= 102400",
        name="attachments_size_check",
    ),
)
