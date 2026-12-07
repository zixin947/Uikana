from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from uuid import UUID

from app.errors import ApiError
from app.store import JsonObject, LocalStore

WORKTREE_INDEX = "projects/worktrees.json"
TEAM_INDEX = "projects/teams.json"


def owned_base(store: LocalStore) -> Path:
    root = store.data_dir.resolve()
    suffix = sha256(str(root).encode()).hexdigest()[:12]
    return root.parent / (".uikana-worktrees-" + suffix)


def managed_paths(store: LocalStore, source: Path) -> dict[str, Path]:
    rows = store.read_items(WORKTREE_INDEX)
    output: dict[str, Path] = {}
    for row in rows:
        identifier = row.get("id")
        if row.get("source") != str(source) or not isinstance(identifier, str):
            continue
        try:
            key = UUID(identifier).hex
        except ValueError:
            continue
        path = owned_base(store) / key
        if row.get("checkout") == str(path):
            output[key] = path
    return output


def managed_record(store: LocalStore, root: Path) -> JsonObject | None:
    base = owned_base(store)
    if root.parent != base:
        return None
    for row in store.read_items(WORKTREE_INDEX):
        if row.get("checkout") == str(root) and row.get("state") in {"ready", "merged"}:
            source = row.get("source")
            if (
                isinstance(source, str)
                and managed_paths(store, Path(source)).get(root.name) == root
            ):
                return row
    raise ApiError(403, "worktree_not_managed", "工作树未由当前应用登记。")


def check_pointer(file: Path, expected: str) -> None:
    if file.is_symlink() or not file.is_file() or file.stat().st_size > 8192:
        raise ApiError(409, "worktree_pointer_invalid", "工作树的 Git 元数据已变更。")
    if file.read_text(encoding="utf-8").strip() != expected:
        raise ApiError(409, "worktree_pointer_invalid", "工作树的 Git 元数据已变更。")


def managed_git_dir(store: LocalStore, root: Path) -> Path:
    record = managed_record(store, root)
    if record is None:
        return root / ".git"
    directory = Path(str(record["source"])) / ".git" / "worktrees" / root.name
    if directory.resolve() != directory or root.resolve() != root:
        raise ApiError(403, "worktree_path_invalid", "工作树路径或元数据不在授权位置。")
    check_pointer(root / ".git", "gitdir: " + str(directory))
    check_pointer(directory / "gitdir", str(root / ".git"))
    check_pointer(directory / "commondir", "../..")
    return directory
