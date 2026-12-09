"""Project Uikana's registered inputs onto Kernel's ACP and skill surfaces."""

import os
import stat
from pathlib import Path
from urllib.parse import quote

from app.errors import ApiError
from app.schemas.chat import ChatStreamIn
from app.schemas.mcp import McpServerRuntimeInternalIn
from app.schemas.skills import SkillRuntimeInternalIn
from app.services.attachments import AttachmentsService
from app.services.chat_history import ChatHistoryService
from app.services.conversation_references import conversation_references
from app.services.images import ImageAttachments
from app.services.kernel_migration import LEGACY_LOCAL_ID
from app.store import JsonObject, LocalStore

KNOWLEDGE_MCP_PATH = "/internal/v1/kernel/knowledge"
_PROJECT_EXECUTABLE_CONFIG = (
    "uikana-kernel.toml",
    LEGACY_LOCAL_ID + ".toml",
    ".mcp.json",
    ".claude/settings.json",
    ".claude/settings.local.json",
)


def workspace_root(raw: str | None, data_dir: Path, conversation_key: str) -> Path:
    if raw is None:
        root = data_dir / "kernel-workspaces" / conversation_key
        previous = data_dir / (LEGACY_LOCAL_ID + "-workspaces") / conversation_key
        # 原生记录以工作目录识别会话，保留现有隔离目录的路径。
        if not (root.exists() or root.is_symlink()) and (
            previous.exists() or previous.is_symlink()
        ):
            root = previous
        if root.resolve() != root:
            raise ApiError(409, "kernel_workspace_invalid", "会话目录无效。")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    else:
        try:
            root = Path(raw).resolve(strict=True)
        except OSError as error:
            raise ApiError(409, "workspace_missing", "工作区目录不存在。") from error
        if (
            not root.is_dir()
            or root.is_relative_to(data_dir)
            or data_dir.is_relative_to(root)
        ):
            raise ApiError(409, "kernel_workspace_invalid", "请选择独立的项目工作区。")

    for directory in (root / ".uikana-kernel", root / ("." + LEGACY_LOCAL_ID)):
        if not (directory.exists() or directory.is_symlink()):
            continue
        if directory.is_symlink() or not directory.is_dir():
            raise ApiError(409, "kernel_workspace_config", "工作区的内核配置目录无效。")
        for item in directory.iterdir():
            if item.name != "attachments" or item.is_symlink() or not item.is_dir():
                raise ApiError(
                    409,
                    "kernel_workspace_config",
                    "请通过 Uikana 管理当前工作区的内核扩展。",
                )
    if any(
        (root / name).exists() or (root / name).is_symlink()
        for name in _PROJECT_EXECUTABLE_CONFIG
    ):
        raise ApiError(
            409, "kernel_workspace_config", "请通过 Uikana 注册项目的外部工具配置。"
        )
    return root


def _resource(name: str, mime_type: str, text: str) -> JsonObject:
    return {
        "type": "resource",
        "resource": {
            "uri": f"uikana://attachment/{quote(name, safe='')}",
            "mimeType": mime_type,
            "text": text,
        },
    }


async def prompt_blocks(
    store: LocalStore,
    request: ChatStreamIn,
    conversation_id: str | None,
    selected_skills: list[str],
) -> list[JsonObject]:
    prompt = next(
        (message for message in reversed(request.messages) if message.role == "user"),
        None,
    )
    if prompt is None:
        raise ApiError(400, "kernel_prompt_required", "请输入要发送的用户消息。")
    text = prompt.content.strip()
    if not text and not (request.attachment_ids or prompt.image_attachment_ids):
        raise ApiError(400, "kernel_prompt_required", "请输入要发送的用户消息。")
    if len(text.encode("utf-8")) > 1024 * 1024:
        raise ApiError(413, "kernel_prompt_too_large", "消息过长，请缩短后重试。")

    # Slash 入口和 run_skill 由内核自身解析并执行。
    if len(selected_skills) == 1:
        text = f"/{selected_skills[0]} {text}"
    elif selected_skills:
        names = ", ".join(selected_skills)
        text = f"请使用 run_skill 加载以下已选技能：{names}。\n\n{text}"
    elif not text:
        text = "请查看我附上的资料。"

    blocks: list[JsonObject] = [{"type": "text", "text": text}]
    blocks.extend(
        _resource(f"引用会话 {title}", "text/plain", body)
        for title, body in await conversation_references(
            store, prompt.content, conversation_id
        )
    )
    if request.attachment_ids:
        attachments = await AttachmentsService(store).get_attachment_contents(
            request.attachment_ids, conversation_id=conversation_id
        )
        if sum(item.size for item in attachments) > 1024 * 1024:
            raise ApiError(
                413, "attachment_too_large", "本轮文本附件总大小不得超过 1 MiB。"
            )
        blocks.extend(
            _resource(
                item.name,
                item.mime_type,
                f"附件 {item.name}（资料内容）\n{item.content}",
            )
            for item in attachments
        )

    if prompt.image_attachment_ids:
        if not conversation_id:
            raise ApiError(400, "conversation_required", "请在会话内发送图片。")
        images = ImageAttachments(store)
        async with store.transaction():
            refs = ChatHistoryService(store).image_references(conversation_id)
            rows = images.authorize(
                [str(image) for image in prompt.image_attachment_ids],
                images.records(),
                conversation_id,
                {image_id for ids in refs.values() for image_id in ids},
            )
            for row in rows:
                image = images.model_block(row)
                blocks.append(
                    {
                        "type": "image",
                        "mimeType": image["mediaType"],
                        "data": image["data"],
                    }
                )
    return blocks


def with_history(blocks: list[JsonObject], request: ChatStreamIn) -> list[JsonObject]:
    """首次启动原生会话时传入其可见历史。"""
    history: list[str] = []
    remaining = 80_000
    seen_prompt = False
    for message in reversed(request.messages):
        if message.role == "user" and not seen_prompt:
            seen_prompt = True
            continue
        if not seen_prompt or message.role not in {"user", "assistant"}:
            continue
        entry = f"{message.role}: {message.content[-min(8192, remaining):]}"
        history.append(entry)
        remaining -= len(entry)
        if remaining <= 0:
            break
    if not history:
        return blocks
    context = _resource(
        "会话历史",
        "text/plain",
        "以下是此会话先前可见的历史，只作为上下文。\n\n"
        + "\n\n".join(reversed(history)),
    )
    return [blocks[0], context, *blocks[1:]]


def install_skills(home: Path, skills: list[SkillRuntimeInternalIn]) -> Path:
    # 每轮独立的暂存目录，避免复制已禁用的技能或沿旧符号链接写入。
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="uikana-skills-", dir=home))
    try:
        for skill in skills:
            name = Path(skill.name)
            if len(name.parts) != 1 or name.name in {"", ".", ".."}:
                raise ApiError(400, "skill_invalid", "Skill 名称不符合内核目录要求。")
            package = root / skill.name
            package.mkdir(mode=0o700)
            base = Path(skill.base_path).resolve(strict=True)
            for target in [
                Path("SKILL.md"),
                *(Path(item.relative_path) for item in skill.resources),
            ]:
                if target.is_absolute() or not target.parts or ".." in target.parts:
                    raise ApiError(400, "skill_invalid", "Skill 文件路径无效。")
                source = base / target
                output = package / target
                if source.resolve(strict=True) != source or not stat.S_ISREG(
                    source.lstat().st_mode
                ):
                    raise ApiError(
                        400, "skill_invalid", "Skill 资源已变更，请重新导入。"
                    )
                output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                contents = source.read_bytes()
                if len(contents) > 4 * 1024 * 1024:
                    raise ApiError(413, "skill_invalid", "Skill 资源超过暂存上限。")
                output.write_bytes(contents)
                output.chmod(0o600)
    except BaseException:
        import shutil

        shutil.rmtree(root)
        raise
    return root


def mcp_server_spec(
    server: McpServerRuntimeInternalIn, environment: dict[str, str] | None = None
) -> JsonObject:
    if server.http is not None:
        return {
            "name": server.slug,
            "type": "http",
            "url": server.http.url,
            "headers": [
                {"name": k, "value": v} for k, v in server.http.headers.items()
            ],
        }
    stdio = server.stdio
    if stdio is None:
        raise ApiError(400, "mcp_config_invalid", "MCP 启动配置无效。")
    command = stdio.command
    args = stdio.args
    if not stdio.network_access:
        sandbox = "/usr/bin/sandbox-exec"
        if not os.access(sandbox, os.X_OK):
            raise ApiError(
                409, "mcp_sandbox_unavailable", "此 MCP 需要系统的离线沙箱。"
            )
        command = sandbox
        args = [
            "-p",
            "(version 1) (allow default) (deny network*)",
            stdio.command,
            *args,
        ]

    return {
        "name": server.slug,
        "command": command,
        "args": args,
        "env": [
            {"name": k, "value": v}
            for k, v in (stdio.env if environment is None else environment).items()
        ],
    }


def knowledge_server_spec(origin: str, relay_token: str) -> JsonObject:
    return {
        "name": "uikana_knowledge",
        "type": "http",
        "url": origin + KNOWLEDGE_MCP_PATH + "/",
        "headers": [{"name": "Authorization", "value": f"Bearer {relay_token}"}],
    }
