from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import registry

mapper_registry = registry()
metadata: MetaData = mapper_registry.metadata


conversation_folders = Table(
    "conversation_folders",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("ix_conversation_folders_updated_at", "updated_at"),
)

conversations = Table(
    "conversations",
    metadata,
    Column("id", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("context_length", Text, nullable=False, server_default="infinite"),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column(
        "branched_from_conversation_id",
        Text,
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column(
        "branched_from_message_id",
        Text,
        ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column(
        "folder_id",
        Text,
        ForeignKey("conversation_folders.id", ondelete="SET NULL"),
        nullable=True,
    ),
    CheckConstraint(
        "context_length in ('0', '5', '10', '15', '20', 'infinite')",
        name="conversations_context_length_check",
    ),
    Index(
        "ix_conversations_branched_from_conversation_id",
        "branched_from_conversation_id",
    ),
    Index("ix_conversations_branched_from_message_id", "branched_from_message_id"),
    Index("ix_conversations_folder_id", "folder_id"),
)

messages = Table(
    "messages",
    metadata,
    Column("id", Text, primary_key=True),
    Column(
        "conversation_id",
        Text,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("role", String(16), nullable=False),
    Column("content", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("sort_order", Integer, nullable=False),
    CheckConstraint(
        "role in ('system', 'user', 'assistant')",
        name="messages_role_check",
    ),
    UniqueConstraint("conversation_id", "sort_order", name="uq_messages_sort_order"),
    Index("ix_messages_conversation_sort_order", "conversation_id", "sort_order"),
)

message_attachments = Table(
    "message_attachments",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column(
        "message_id",
        Text,
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("name", Text, nullable=False),
    Column("size", Integer, nullable=False),
    Column("content", Text, nullable=False),
    Column("sort_order", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("size >= 0", name="message_attachments_size_check"),
    UniqueConstraint(
        "message_id",
        "sort_order",
        name="uq_message_attachments_sort_order",
    ),
    Index("ix_message_attachments_message_sort_order", "message_id", "sort_order"),
)

conversation_context_dividers = Table(
    "conversation_context_dividers",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column(
        "conversation_id",
        Text,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "message_id",
        Text,
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint(
        "conversation_id",
        "message_id",
        name="uq_conversation_context_dividers_message",
    ),
    Index(
        "ix_conversation_context_dividers_conversation",
        "conversation_id",
        "created_at",
    ),
)

desktop_state = Table(
    "desktop_state",
    metadata,
    Column("id", SmallInteger, primary_key=True),
    Column(
        "active_conversation_id",
        Text,
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("legacy_chat_data_imported_at", DateTime(timezone=True), nullable=True),
    Column("legacy_chat_data_import_hash", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("id = 1", name="desktop_state_singleton_check"),
)
