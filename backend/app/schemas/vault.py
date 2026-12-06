from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class VaultModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class VaultSummary(VaultModel):
    vault_id: UUID = Field(alias="vaultId")
    display_name: str = Field(alias="displayName", min_length=1, max_length=160)
    inbox_path: str = Field(alias="inboxPath", max_length=4096)
    enabled: bool
    allow_agent_writes: bool = Field(alias="allowAgentWrites")
    is_obsidian_vault: bool = Field(alias="isObsidianVault")


class VaultRegisterIn(VaultModel):
    root_path: str = Field(alias="rootPath", min_length=1, max_length=4096)


class VaultSettingsIn(VaultModel):
    vault_id: UUID = Field(alias="vaultId")
    display_name: str = Field(alias="displayName", min_length=1, max_length=160)
    inbox_path: str = Field(alias="inboxPath", max_length=4096)
    enabled: bool
    allow_agent_writes: bool = Field(alias="allowAgentWrites")


class VaultEntry(VaultModel):
    path: str
    name: str
    kind: Literal["note", "directory"]


class VaultNote(VaultModel):
    path: str
    content: str
    revision: str


class VaultNoteCreateIn(VaultModel):
    directory: str | None = Field(default=None, max_length=4096)


class VaultSaveIn(VaultModel):
    content: str = Field(max_length=2_097_152)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class VaultDirectoryIn(VaultModel):
    path: str = Field(min_length=1, max_length=4096)


class VaultRenameIn(VaultDirectoryIn):
    name: str = Field(min_length=1, max_length=255)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class VaultMediaOut(VaultModel):
    path: str


class VaultLinkOut(VaultModel):
    paths: list[str]
    fragment: str = ""


class VaultFocus(VaultModel):
    vault_id: UUID = Field(alias="vaultId")
    path: str = Field(max_length=4096)
    kind: Literal["note", "directory"]


class VaultAttribution(VaultFocus):
    display_name: str = Field(alias="displayName")


class VaultAccessOut(VaultModel):
    token: str
    expires_at: int = Field(alias="expiresAt")
