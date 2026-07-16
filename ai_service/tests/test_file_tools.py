import errno
import os
from pathlib import Path
from typing import Any

import pytest

from file_tools import WorkspaceFileError, WorkspaceFileTools


def test_read_write_edit_happy_path_and_atomic_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tools = WorkspaceFileTools(protected_roots=())
    replacements: list[tuple[Path, Path]] = []
    original_replace = os.replace

    def tracking_replace(source: str | Path, target: str | Path) -> None:
        source_path = Path(source)
        target_path = Path(target)
        assert source_path.parent == target_path.parent
        assert source_path.is_file()
        replacements.append((source_path, target_path))
        original_replace(source, target)

    monkeypatch.setattr("file_tools.os.replace", tracking_replace)

    written = tools.write_file(str(workspace), "notes.txt", "第一版")
    read = tools.read_file(str(workspace), "notes.txt")
    edited = tools.edit_file(str(workspace), "notes.txt", "第一版", "第二版")

    assert written["ok"] is True
    assert read == {
        "ok": True,
        "path": "notes.txt",
        "content": "第一版",
        "size": len("第一版".encode()),
    }
    assert edited["replacements"] == 1
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "第二版"
    assert len(replacements) == 2
    assert not list(workspace.glob(".*.tmp"))


@pytest.mark.parametrize(
    "relative_path",
    [
        "/etc/passwd",
        "../outside.txt",
        "nested/../../outside.txt",
        ".ssh/config",
        ".gnupg/pubring.kbx",
        ".data/store/v1/settings.json",
        ".git/hooks/pre-commit",
    ],
)
def test_rejects_absolute_parent_and_protected_paths(
    tmp_path: Path,
    relative_path: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tools = WorkspaceFileTools(protected_roots=())

    with pytest.raises(WorkspaceFileError) as captured:
        tools.write_file(str(workspace), relative_path, "blocked")

    assert captured.value.code == "path_escape_denied"


def test_rejects_parent_and_target_symlink_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    (workspace / "linked-parent").symlink_to(outside, target_is_directory=True)
    (workspace / "linked-file.txt").symlink_to(outside / "secret.txt")
    tools = WorkspaceFileTools(protected_roots=())

    with pytest.raises(WorkspaceFileError) as parent_error:
        tools.write_file(str(workspace), "linked-parent/new.txt", "blocked")
    with pytest.raises(WorkspaceFileError) as target_error:
        tools.read_file(str(workspace), "linked-file.txt")

    assert parent_error.value.code == "path_escape_denied"
    assert target_error.value.code == "path_escape_denied"
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "secret"


def test_rejects_oversized_read_and_write(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "large.txt").write_text("12345", encoding="utf-8")
    tools = WorkspaceFileTools(max_file_bytes=4, protected_roots=())

    with pytest.raises(WorkspaceFileError) as oversized:
        tools.read_file(str(workspace), "large.txt")
    with pytest.raises(WorkspaceFileError) as oversized_write:
        tools.write_file(str(workspace), "new.txt", "12345")

    assert oversized.value.code == "file_too_large"
    assert oversized_write.value.code == "file_too_large"


def test_rejects_binary_and_ambiguous_edit_with_independent_limits(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "binary.dat").write_bytes(b"text\x00binary")
    (workspace / "repeat.txt").write_text("same same", encoding="utf-8")
    tools = WorkspaceFileTools(protected_roots=())

    with pytest.raises(WorkspaceFileError) as binary:
        tools.read_file(str(workspace), "binary.dat")
    with pytest.raises(WorkspaceFileError) as ambiguous:
        tools.edit_file(str(workspace), "repeat.txt", "same", "new")

    assert binary.value.code == "binary_file_denied"
    assert ambiguous.value.code == "edit_match_not_unique"
    assert ambiguous.value.detail == {"matchCount": 2}


def test_rejects_non_utf8_without_nul_byte(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace-invalid-utf8"
    workspace.mkdir()
    (workspace / "invalid.txt").write_bytes(b"\xff\xfeplain")
    tools = WorkspaceFileTools(protected_roots=())

    with pytest.raises(WorkspaceFileError) as captured:
        tools.read_file(str(workspace), "invalid.txt")

    assert captured.value.code == "binary_file_denied"


def test_mutation_plan_detects_parent_move_and_symlink_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace-plan"
    nested = workspace / "nested"
    outside = tmp_path / "outside-plan"
    nested.mkdir(parents=True)
    outside.mkdir()
    tools = WorkspaceFileTools(protected_roots=())
    plan = tools.prepare_write(str(workspace), "nested/new.txt", "planned")
    moved = workspace / "moved"
    nested.rename(moved)
    nested.symlink_to(outside, target_is_directory=True)

    with pytest.raises(WorkspaceFileError) as captured:
        tools.apply_mutation(plan)

    assert captured.value.code == "path_escape_denied"
    assert not (outside / "new.txt").exists()


def test_mutation_plan_hashes_and_rechecks_external_changes(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace-conflict"
    workspace.mkdir()
    target = workspace / "value.txt"
    target.write_text("before", encoding="utf-8")
    tools = WorkspaceFileTools(protected_roots=())
    plan = tools.prepare_write(str(workspace), "value.txt", "after")

    assert plan.before_sha256 is not None
    assert plan.before_size == len(b"before")
    assert plan.after_sha256 is not None
    assert plan.after_size == len(b"after")
    target.write_text("external", encoding="utf-8")
    with pytest.raises(WorkspaceFileError) as captured:
        tools.apply_mutation(plan)

    assert captured.value.code == "file_change_conflict"
    assert target.read_text(encoding="utf-8") == "external"


@pytest.mark.parametrize("error_number", [errno.EPERM, errno.EACCES])
def test_maps_tcc_permission_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_number: int,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tools = WorkspaceFileTools(protected_roots=())

    def denied(_: str) -> Any:
        raise OSError(error_number, "Operation not permitted")

    monkeypatch.setattr("file_tools.os.scandir", denied)

    with pytest.raises(WorkspaceFileError) as captured:
        tools.check_read_access(str(workspace))

    assert captured.value.code == "workspace_tcc_permission_denied"
    assert captured.value.detail["workspacePath"] == str(workspace.resolve())
    assert captured.value.detail["runtimeOwner"] == tools.runtime_owner
    assert "系统设置" in captured.value.detail["recoveryHint"]


def test_maps_write_permission_error_to_tcc_denied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tools = WorkspaceFileTools(protected_roots=())

    def denied_open(*_: Any, **__: Any) -> int:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr("file_tools.os.open", denied_open)

    with pytest.raises(WorkspaceFileError) as captured:
        tools.check_write_access(str(workspace))

    assert captured.value.code == "workspace_tcc_permission_denied"


def test_protected_business_data_root_is_denied(tmp_path: Path) -> None:
    data_dir = tmp_path / "backend-data"
    data_dir.mkdir()
    tools = WorkspaceFileTools(protected_roots=(str(data_dir),))

    with pytest.raises(WorkspaceFileError) as captured:
        tools.write_file(str(data_dir), "store.json", "blocked")

    assert captured.value.code == "path_escape_denied"
