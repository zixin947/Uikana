from app.schemas.skills import AgentExtensionsSnapshotInternalIn
from app.services.extensions import ExtensionRegistryService
from app.services.mcp import McpService
from app.services.skills import SkillService
from app.store import LocalStore


class ExtensionSnapshotService:
    """按全局 registry 与会话负向例外构建不可变 v2 snapshot。"""

    def __init__(self, store: LocalStore, mcp_service: McpService) -> None:
        self._store = store
        self._mcp = mcp_service

    async def build_snapshot(
        self,
        *,
        conversation_id: str | None,
        selected_skill_ids: list[str],
        ancestors: tuple[str, ...] = (),
    ) -> AgentExtensionsSnapshotInternalIn:
        disabled_skill_ids: list[str] = []
        disabled_mcp_server_ids: list[str] = []
        registry = ExtensionRegistryService(self._store)
        for owner in (conversation_id, *ancestors):
            if owner is not None:
                overrides = await registry.get_overrides(owner)
                disabled_skill_ids.extend(overrides.disabled_skill_ids)
                disabled_mcp_server_ids.extend(overrides.disabled_mcp_server_ids)
        skills = await SkillService(self._store).build_snapshot(
            selected_skill_ids=selected_skill_ids,
            disabled_skill_ids=disabled_skill_ids,
        )
        return await self._mcp.extend_snapshot(skills, disabled_mcp_server_ids)
