"""将用户勾选的项目绑定到本回合的工作区身份和权限快照。"""

from pathlib import Path
from typing import TYPE_CHECKING

from app.errors import ApiError
from app.services.turn_anchors import workspace_identity
from app.store import JsonObject, LocalStore

if TYPE_CHECKING:
    from app.services.agent_runtime import AgentRuntimeService


def _conflict() -> ApiError:
    return ApiError(
        409, "agent_team_project_conflict", "项目授权已失效，请重新选择项目。"
    )


def freeze_projects(
    runtime: "AgentRuntimeService", source: JsonObject, ids: list[str]
) -> list[JsonObject]:
    if len(set(ids)) != len(ids):
        raise _conflict()
    source_path = Path(source["workspace_path"]).resolve()
    used = [source_path, runtime._store.data_dir.resolve()]
    result = []
    for project_id in ids:
        target = runtime._require_conversation(project_id)
        path = target.get("workspace_path")
        identity = workspace_identity(path)
        if (
            not isinstance(path, str)
            or not identity
            or not target.get("workspace_id")
            or project_id == source["id"]
        ):
            raise _conflict()
        canonical = Path(path).resolve(strict=True)
        if any(
            canonical.is_relative_to(root) or root.is_relative_to(canonical)
            for root in used
        ):
            raise _conflict()
        used.append(canonical)
        result.append(
            {
                "projectId": project_id,
                "workspaceId": target["workspace_id"],
                "workspacePath": str(canonical),
                "workspaceIdentity": identity,
                "title": str(target["title"])[:160],
                "toolApprovalMode": target.get("tool_approval_mode", "ask"),
                "permissionRules": runtime._runtime_permission_rule_payloads(
                    project_id, target
                ),
            }
        )
    return result


def verify_project(
    store: LocalStore, grant: JsonObject, *, permissions: bool = True
) -> None:
    from app.services.agent_runtime import AgentRuntimeService

    runtime = AgentRuntimeService(store)
    target = runtime._require_conversation(grant["projectId"])
    path = target.get("workspace_path")
    if (
        target.get("workspace_id") != grant["workspaceId"]
        or workspace_identity(path) != grant["workspaceIdentity"]
        or workspace_identity(grant["workspacePath"]) != grant["workspaceIdentity"]
        or (
            permissions
            and (
                target.get("tool_approval_mode", "ask") != grant["toolApprovalMode"]
                or runtime._runtime_permission_rule_payloads(grant["projectId"], target)
                != grant["permissionRules"]
            )
        )
    ):
        raise _conflict()
