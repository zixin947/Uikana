"""项目声明的验收命令，只绑定事实，执行仍走原工具入口。"""

import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

from pydantic import Field

from file_tools import WorkspaceFileError, WorkspaceFileTools
from harness.intent import command_identity
from harness.protocol import HarnessPayload

PROJECT_CHECKS_PATH = ".uikana/checks.json"
MAX_PROJECT_CHECKS = 12


class InheritedCheck(HarnessPayload):
    command_key: Annotated[str, Field(alias="commandKey", pattern=r"^[0-9a-f]{64}$")]
    expected_exit: Annotated[
        int, Field(alias="expectedExitCode", strict=True, ge=0, le=255)
    ]


class InheritedProjectChecks(HarnessPayload):
    checks: dict[
        Annotated[str, Field(pattern=r"^project-[0-9a-f]{32}$")], InheritedCheck
    ] = Field(max_length=MAX_PROJECT_CHECKS)
    seen_manifest: bool = Field(alias="seenManifest", strict=True)


@dataclass(frozen=True)
class ProjectCheck:
    check_id: str
    name: str
    argv: tuple[str, ...] = field(repr=False)
    cwd: str
    expected_exit: int
    command_key: str = field(repr=False)

    @classmethod
    def parse(cls, value: Any, workspace: str) -> "ProjectCheck":
        if not isinstance(value, dict) or set(value) != {
            "id",
            "argv",
            "cwd",
            "expectedExitCode",
        }:
            raise ValueError("项目验收项格式无效。")
        name, argv, cwd, exit_code = (
            value["id"],
            value["argv"],
            value["cwd"],
            value["expectedExitCode"],
        )
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", name)
            or not isinstance(argv, list)
            or not 1 <= len(argv) <= 32
            or not all(
                isinstance(arg, str) and 0 < len(arg) <= 512 and "\0" not in arg
                for arg in argv
            )
            or not isinstance(cwd, str)
            or not cwd
            or len(cwd) > 512
            or type(exit_code) is not int
            or not 0 <= exit_code <= 255
        ):
            raise ValueError("项目验收参数无效。")
        if Path(argv[0]).name in {
            "sh",
            "bash",
            "zsh",
            "dash",
            "fish",
            "ksh",
            "csh",
            "tcsh",
            "env",
            "eval",
            "exec",
        }:
            raise ValueError("项目验收不能使用 shell 包装命令。")
        relative = PurePosixPath(cwd)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("项目验收目录无效。")
        root = Path(workspace).resolve()
        directory = root
        for part in relative.parts:
            directory /= part
            if directory.is_symlink():
                raise ValueError("项目验收目录不能使用符号链接。")
        if not directory.is_dir():
            raise ValueError("项目验收目录无效。")
        key = command_identity(shlex.join(argv), str(root), cwd)
        if key is None:
            raise ValueError("项目验收必须使用单条命令的字面参数。")
        identity = hashlib.sha256(f"{name}\0{key}\0{exit_code}".encode()).hexdigest()
        return cls("project-" + identity[:32], name, tuple(argv), cwd, exit_code, key)


@dataclass(frozen=True)
class Manifest:
    checks: tuple[ProjectCheck, ...] = ()
    invalid: bool = False
    missing: bool = False

    @classmethod
    def read(cls, tools: WorkspaceFileTools, workspace: str) -> "Manifest":
        try:
            content = tools.read_project_configuration(
                workspace, PROJECT_CHECKS_PATH, limit=32 * 1024
            )
        except WorkspaceFileError:
            return cls(invalid=True)
        if content is None:
            return cls(missing=True)
        try:
            raw = json.loads(content, object_pairs_hook=_unique_keys)
            if not isinstance(raw, dict) or set(raw) != {"checks"}:
                return cls(invalid=True)
            entries = raw["checks"]
            if not isinstance(entries, list) or len(entries) > MAX_PROJECT_CHECKS:
                return cls(invalid=True)
            checks = tuple(ProjectCheck.parse(entry, workspace) for entry in entries)
            if len({check.name for check in checks}) != len(checks):
                return cls(invalid=True)
            return cls(checks)
        except (OSError, ValueError, RuntimeError):
            return cls(invalid=True)


@dataclass
class ProjectVerification:
    checks: dict[str, ProjectCheck] = field(default_factory=dict, repr=False)
    invalid: bool = False
    seen_manifest: bool = False

    @classmethod
    def for_turn(
        cls, inherited: InheritedProjectChecks | None
    ) -> "ProjectVerification":
        if inherited is None:
            return cls()
        return cls(
            checks={
                key: ProjectCheck(
                    key, key, (), ".", item.expected_exit, item.command_key
                )
                for key, item in inherited.checks.items()
            },
            seen_manifest=inherited.seen_manifest,
        )

    def observe(self, manifest: Manifest) -> None:
        additions = {check.check_id: check for check in manifest.checks}
        self.invalid = (
            manifest.invalid
            or self.seen_manifest
            and manifest.missing
            or len(self.checks.keys() | additions.keys()) > MAX_PROJECT_CHECKS
        )
        self.seen_manifest |= not manifest.missing and not manifest.invalid
        if not self.invalid:
            self.checks.update(additions)

    def model_context(self) -> str:
        return json.dumps(
            [
                {
                    "id": check.name,
                    "argv": check.argv,
                    "cwd": check.cwd,
                    "expectedExitCode": check.expected_exit,
                }
                for check in self.checks.values()
                if check.argv
            ],
            ensure_ascii=False,
        )


def _unique_keys(fields: list[tuple[str, Any]]) -> dict[str, Any]:
    unique = dict(fields)
    if len(fields) != len(unique):
        raise ValueError("项目验收声明包含重复字段。")
    return unique
