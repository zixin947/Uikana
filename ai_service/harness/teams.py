"""子任务配置和隔离编辑。工作区变更仍由父回合经审核提交。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from unicodedata import normalize
from uuid import UUID, uuid4

from pydantic import Field, RootModel

from file_tools import WorkspaceFileError, WorkspaceFileTools
from harness.protocol import HarnessPayload, SubtaskRequest

TEAM_TOOL = "delegate_tasks"
PROFILE_PATH = ".uikana/agents.json"
EDIT_LIMIT = 32768


def workspace_identity(path: str) -> str | None:
    try:
        directory = Path(path).resolve(strict=True)
        info = directory.stat()
        if directory.is_dir():
            return hashlib.sha256(
                f"{directory}\0{info.st_dev}\0{info.st_ino}".encode()
            ).hexdigest()
    except (OSError, RuntimeError):
        pass
    return None


class Profile(HarnessPayload):
    instructions: str = Field(min_length=1, max_length=2000)
    model: str | None = Field(default=None, min_length=1, max_length=160)
    writable: bool = Field(default=False, strict=True)


class ProfileCatalog(RootModel[dict[str, Profile]]):
    root: dict[str, Profile] = Field(max_length=12)


BUILTIN_PROFILES = {
    "researcher": Profile(instructions="阅读授权文件，汇总发现并注明路径。"),
    "reviewer": Profile(instructions="检查授权文件，报告缺陷和有依据的建议。"),
    "implementer": Profile(
        instructions="在隔离副本中完成委派的文本编辑，交给父回合审核合入。",
        writable=True,
    ),
}


class TaskSpec(SubtaskRequest):
    profile_id: str = Field(
        default="researcher", alias="profileId", pattern=r"^[a-z][a-z0-9_-]{0,39}$"
    )
    write_paths: list[str] = Field(
        default_factory=list, alias="writePaths", max_length=4
    )
    project_id: str | None = Field(
        default=None, alias="projectId", min_length=1, max_length=160
    )
    continue_session_id: UUID | None = Field(default=None, alias="continueSessionId")


class TeamRequest(HarnessPayload):
    tasks: list[TaskSpec] = Field(min_length=1, max_length=4)


TEAM_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TEAM_TOOL,
        "description": "并行委派最多四项互相独立的工作，每项绑定角色与文件范围。",
        "parameters": {
            "type": "object",
            "required": ["tasks"],
            "additionalProperties": False,
            "properties": {
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 4,
                    "items": TaskSpec.model_json_schema(by_alias=True),
                }
            },
        },
    },
}


def disjoint_writers(tasks: list[TaskSpec]) -> bool:
    paths: list[tuple[tuple[str, ...], int, bool, str | None]] = []
    for index, task in enumerate(tasks):
        if not set(task.write_paths) <= set(task.relative_paths):
            return False
        if len(set(task.write_paths)) != len(task.write_paths):
            return False
        for path in task.relative_paths:
            parts = tuple(normalize("NFC", part).casefold() for part in path.split("/"))
            paths.append((parts, index, path in task.write_paths, task.project_id))
    return all(
        not (
            project == other_project
            and (write or other_write)
            and (index != other_index or parts == other)
            and parts[: min(len(parts), len(other))]
            == other[: min(len(parts), len(other))]
        )
        for i, (parts, index, write, project) in enumerate(paths)
        for other, other_index, other_write, other_project in paths[i + 1 :]
    )


@dataclass
class Proposal:
    path: str
    target: Path
    before_sha256: str | None
    content: str | None
    changed: bool = False
    id: str = field(default_factory=lambda: str(uuid4()))
    project_id: str | None = None


class Overlay:
    def __init__(
        self,
        file_tools: WorkspaceFileTools,
        workspace: str,
        paths: list[str],
        *,
        identity: str,
    ) -> None:
        self.files: dict[str, Proposal] = {}
        for path in paths:
            target, content = file_tools.capture_delegated_text(
                workspace, path, limit=EDIT_LIMIT, workspace_identity=identity
            )
            if not target.parent.is_dir():
                raise WorkspaceFileError("path_not_found", "委派文件的父目录不存在。")
            self.files[path] = Proposal(
                path,
                target,
                (
                    hashlib.sha256(content.encode()).hexdigest()
                    if content is not None
                    else None
                ),
                content,
            )

    def fork(self, paths: list[str]) -> Overlay:
        overlay = object.__new__(Overlay)
        overlay.files = {
            path: replace(self.files[path], changed=False, id=str(uuid4()))
            for path in paths
        }
        return overlay

    @classmethod
    def visible(cls, inherited: Overlay | None, own: Overlay | None) -> Overlay | None:
        if inherited is None or own is None:
            return own or inherited
        overlay = object.__new__(cls)
        overlay.files = {**inherited.files, **own.files}
        return overlay

    def write(self, path: str, text: str) -> dict[str, object]:
        item = self.files[path]
        data = text.encode("utf-8")
        if len(data) > EDIT_LIMIT or "\x00" in text:
            raise WorkspaceFileError(
                "agent_team_file_invalid", "子任务仅支持 32 KiB 内的文本文件。"
            )
        item.changed = item.before_sha256 != hashlib.sha256(data).hexdigest()
        item.content = text
        return {"ok": True, "path": path, "size": len(data), "staged": True}

    def read(self, path: str) -> dict[str, object]:
        item = self.files[path]
        if item.content is None:
            raise WorkspaceFileError("file_not_found", "该文件尚未创建。")
        return {
            "ok": True,
            "path": path,
            "content": item.content,
            "size": len(item.content.encode()),
        }
