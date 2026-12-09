from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MemoryFactOut(BaseModel):
    """一条项目记忆；scope 为 global 时对所有项目生效。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    scope: Literal["project", "global"]
    title: str
    description: str
    type: str
    body: str
    updated_at: int | None = Field(alias="updatedAt")


class MemoryFactsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[MemoryFactOut]


class MemoryFactUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=20000)
