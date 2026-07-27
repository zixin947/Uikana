from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

WorkspaceEntryKind = Literal["file", "directory"]
WorkspaceSearchKind = Literal["file", "directory", "all"]
WorkspacePreviewKind = Literal[
    "text",
    "binary",
    "image",
    "pdf",
    "docx",
    "xlsx",
    "pptx",
    "unsupported",
]
WorkspacePreviewItemCountKind = Literal["pages", "sheets", "slides"]


class WorkspaceEntryOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    path: str
    name: str
    kind: WorkspaceEntryKind
    size: int = Field(ge=0)
    updated_at: int = Field(alias="updatedAt")


class WorkspaceTreeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: str
    entries: list[WorkspaceEntryOut]
    truncated: bool


class WorkspaceSearchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[WorkspaceEntryOut]


class WorkspaceFilePreviewOut(WorkspaceEntryOut):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["file"] = "file"
    encoding: str | None = None
    content: str | None = None
    binary: bool
    truncated: bool
    preview_kind: WorkspacePreviewKind = Field(alias="previewKind")
    mime_type: str | None = Field(default=None, alias="mimeType")
    media_available: bool = Field(alias="mediaAvailable")
    render_available: bool = Field(alias="renderAvailable")
    editable: bool
    item_count: int | None = Field(default=None, alias="itemCount", ge=0)
    item_count_kind: WorkspacePreviewItemCountKind | None = Field(
        default=None, alias="itemCountKind"
    )


class WorkspaceFileCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    kind: WorkspaceEntryKind
    content: str | None = None
    overwrite: bool = False

    @model_validator(mode="after")
    def validate_content(self) -> "WorkspaceFileCreateIn":
        if self.kind == "directory" and self.content is not None:
            raise ValueError("创建目录时不能提供文件内容。")
        return self


class WorkspaceFileUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    path: str
    new_path: str | None = Field(default=None, alias="newPath")
    content: str | None = None
    expected_sha256: str | None = Field(default=None, alias="expectedSha256")

    @model_validator(mode="after")
    def validate_change(self) -> "WorkspaceFileUpdateIn":
        if self.new_path is None and self.content is None:
            raise ValueError("至少需要提供 newPath 或 content。")
        return self
