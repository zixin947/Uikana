from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class GitFileOut(BaseModel):
    path: str
    staged: str | None
    working: str | None
    selectable: bool


class GitStatusOut(BaseModel):
    branch: str | None
    branches: list[str]
    head: str | None
    revision: str
    files: list[GitFileOut]
    busy: bool
    remotes: list[str]
    upstream: str | None
    ahead: int
    behind: int


class GitDiffOut(BaseModel):
    text: str
    truncated: bool
    binary: bool = False


class GitMutationBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class GitStageIn(GitMutationBase):
    action: Literal["stage", "unstage"]
    path: str = Field(min_length=1, max_length=4096)


class GitCommitIn(GitMutationBase):
    action: Literal["commit"]
    message: str = Field(min_length=1, max_length=4000)


class GitSwitchIn(GitMutationBase):
    action: Literal["switch"]
    branch: str = Field(min_length=1, max_length=512)


class GitCreateBranchIn(GitMutationBase):
    action: Literal["create_branch"]
    branch: str = Field(min_length=1, max_length=200)


class GitRemoteIn(GitMutationBase):
    action: Literal["push", "pull"]


GitMutationIn = Annotated[
    GitStageIn | GitCommitIn | GitSwitchIn | GitCreateBranchIn | GitRemoteIn,
    Field(discriminator="action"),
]
