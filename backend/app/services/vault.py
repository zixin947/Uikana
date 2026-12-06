import os
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from app.errors import ApiError
from app.schemas.vault import VaultFocus, VaultSettingsIn, VaultSummary
from app.services.vault_files import VaultFiles, open_directory, vault_parts
from app.store import LocalStore

_CONFIG = "vault/config.json"


@dataclass(frozen=True)
class VaultBinding:
    summary: VaultSummary
    root: Path
    identity: tuple[int, int]

    def files(self) -> VaultFiles:
        return VaultFiles(self.root, self.identity, self.summary.inbox_path)

    def focus(self, requested: VaultFocus | None) -> VaultFocus | None:
        if (
            requested is not None
            and requested.vault_id == self.summary.vault_id
            and self.files().focus_exists(requested.path, requested.kind)
        ):
            return requested
        return None


class VaultService:
    def __init__(self, store: LocalStore) -> None:
        self.store = store

    def configured(self) -> VaultBinding | None:
        record = self.store.read_json(_CONFIG)
        if not isinstance(record, dict):
            return None
        return VaultBinding(
            VaultSummary.model_validate(record["summary"]),
            Path(record["root"]),
            (record["device"], record["inode"]),
        )

    def require(self, vault_id: UUID, *, enabled: bool = True) -> VaultBinding:
        binding = self.configured()
        if binding is None or binding.summary.vault_id != vault_id:
            raise ApiError(404, "vault_unavailable", "笔记库已切换，请重新打开。")
        if enabled and not binding.summary.enabled:
            raise ApiError(409, "vault_disabled", "请先启用 Obsidian 笔记库。")
        return binding

    def register(self, value: str) -> VaultSummary:
        selected = Path(value)
        try:
            if not selected.is_absolute() or selected.is_symlink():
                raise ValueError("vault root")
            root = selected.resolve(strict=True)
            data = self.store.data_dir
            if (
                root in {Path.home().resolve(), Path(root.anchor)}
                or root.is_relative_to(data)
                or data.is_relative_to(root)
            ):
                raise ValueError("protected root")
            with open_directory(root) as fd:
                info = os.fstat(fd)
                if info.st_uid != os.getuid():
                    raise ValueError("vault owner")
                try:
                    obsidian = stat.S_ISDIR(
                        os.stat(".obsidian", dir_fd=fd, follow_symlinks=False).st_mode
                    )
                except FileNotFoundError:
                    obsidian = False
        except (OSError, ValueError, RuntimeError):
            raise ApiError(
                422, "vault_root_invalid", "请选择当前用户拥有的独立笔记目录。"
            ) from None
        previous = self.configured()
        identity = (info.st_dev, info.st_ino)
        if previous and previous.root == root and previous.identity == identity:
            return previous.summary
        summary = VaultSummary(
            vaultId=uuid4(),
            displayName=root.name[:160],
            inboxPath="Inbox",
            enabled=True,
            allowAgentWrites=False,
            isObsidianVault=obsidian,
        )
        self._save(VaultBinding(summary, root, identity))
        if previous is not None:
            self._revoke(previous.summary.vault_id)
        return summary

    def update(self, value: VaultSettingsIn) -> VaultSummary:
        old = self.require(value.vault_id, enabled=False)
        vault_parts(value.inbox_path, root=True)
        name = value.display_name.strip()
        if not name or any(ord(char) < 32 for char in name):
            raise ApiError(422, "vault_name_invalid", "请输入有效的笔记库名称。")
        summary = VaultSummary(
            vaultId=value.vault_id,
            displayName=name,
            inboxPath=value.inbox_path,
            enabled=value.enabled,
            allowAgentWrites=value.allow_agent_writes,
            isObsidianVault=old.summary.is_obsidian_vault,
        )
        self._save(VaultBinding(summary, old.root, old.identity))
        if old.summary.enabled and not summary.enabled:
            self._revoke(summary.vault_id)
        return summary

    def _save(self, binding: VaultBinding) -> None:
        self.store.write_json(
            _CONFIG,
            {
                "summary": binding.summary.model_dump(mode="json", by_alias=True),
                "root": str(binding.root),
                "device": binding.identity[0],
                "inode": binding.identity[1],
            },
        )

    def _revoke(self, vault_id: UUID) -> None:
        if self.store.kernel_runtime is not None:
            self.store.kernel_runtime.revoke_vault(vault_id)


def vault_attributions_path(
    store: LocalStore, conversation_id: str, message_id: str
) -> str:
    conversation = store.opaque_component(conversation_id)
    message = store.opaque_component(message_id)
    return f"vault/references/{conversation}/{message}.json"
