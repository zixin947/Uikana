import asyncio
import io
import json
import os
import shutil
import socket
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import AsyncClient

from app.errors import ApiError
from app.schemas.chat import ChatStreamIn
from app.schemas.skills import SkillCreateIn, SkillUpdateIn
from app.services import skills as skills_module
from app.services.extensions import (
    EXTENSIONS_MANIFEST,
    SKILLS_EVENTS,
    SKILLS_INDEX,
)
from app.services.skills import RESOURCE_LIMIT, SkillService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class FakeRemoteSkillClient:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    async def __aenter__(self) -> "FakeRemoteSkillClient":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    @asynccontextmanager
    async def stream(self, method: str, url: str) -> AsyncIterator[httpx.Response]:
        assert method == "GET"
        self.urls.append(url)
        if not self.responses:
            raise AssertionError("缺少远程 Skill 响应。")
        yield self.responses.pop(0)


def public_getaddrinfo(
    host: str,
    port: int,
    *_args: object,
    **_kwargs: object,
) -> list[tuple[Any, ...]]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def zip_skill_package(name: str = "remote-zip-skill") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "package/SKILL.md",
            "---\n"
            f"name: {name}\n"
            "description: 从 zip 下载的 Skill\n"
            "---\n"
            "zip skill instructions\n",
        )
        archive.writestr("package/references/guide.md", "zip resource")
    return buffer.getvalue()


def skill_payload(
    name: str, instructions: str = "按步骤处理当前任务。"
) -> dict[str, Any]:
    return {
        "name": name,
        "description": f"{name} description",
        "instructions": instructions,
        "license": "Proprietary",
        "compatibility": "Uikana",
        "metadata": {"version": "1.0.0"},
        "allowedTools": ["read_file"],
        "enabled": True,
    }


async def create_skill(
    service: SkillService,
    name: str,
    instructions: str = "按步骤处理当前任务。",
) -> str:
    created = await service.create_skill(
        SkillCreateIn.model_validate(skill_payload(name, instructions))
    )
    return created.id


async def test_global_skill_crud_cursor_uniqueness_and_revision(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        alpha = await client.post("/api/v1/skills", json=skill_payload("alpha"))
        beta = await client.post("/api/v1/skills", json=skill_payload("beta"))
        duplicate = await client.post("/api/v1/skills", json=skill_payload("alpha"))
        first = await client.get("/api/v1/skills", params={"limit": 1})
        second = await client.get(
            "/api/v1/skills",
            params={"limit": 1, "cursor": first.json()["nextCursor"]},
        )
        invalid_cursor = await client.get("/api/v1/skills", params={"cursor": "%%%"})

        assert alpha.status_code == beta.status_code == 201
        assert duplicate.status_code == 400
        assert duplicate.json()["code"] == "skill_name_conflict"
        assert first.status_code == second.status_code == 200
        assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]
        assert invalid_cursor.status_code == 400
        assert invalid_cursor.json()["code"] == "invalid_skill_cursor"

        skill_id = alpha.json()["id"]
        revision = alpha.json()["revision"]
        updated = await client.patch(
            f"/api/v1/skills/{skill_id}",
            json={"description": "updated", "expectedRevision": revision},
        )
        conflict = await client.patch(
            f"/api/v1/skills/{skill_id}",
            json={"description": "stale", "expectedRevision": revision},
        )
        deleted = await client.delete(f"/api/v1/skills/{skill_id}")

    assert updated.status_code == 200
    assert updated.json()["revision"] == revision + 1
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {"currentRevision": revision + 1}
    assert deleted.status_code == 204


async def test_import_local_skill_package_copies_validated_directory(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    package = tmp_path / "local-skill"
    (package / "references").mkdir(parents=True)
    (package / "SKILL.md").write_text(
        "---\n"
        "name: local-import\n"
        "description: 从本地导入的 Skill\n"
        "license: Proprietary\n"
        "metadata:\n"
        "  version: 1.2.3\n"
        "allowed-tools:\n"
        "  - read_file\n"
        "---\n"
        "请优先读取 references/guide.md。\n",
        encoding="utf-8",
    )
    (package / "references" / "guide.md").write_text("本地资源正文", encoding="utf-8")

    async with api_client as client:
        imported = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )
        duplicate = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )

        assert imported.status_code == 201
        body = imported.json()
        assert body["name"] == "local-import"
        assert body["enabled"] is True
        assert body["resourceCount"] == 1
        assert body["validationStatus"] == "valid"
        assert duplicate.status_code == 400
        assert duplicate.json()["code"] == "skill_name_conflict"

        skill_id = body["id"]
        detail = await client.get(f"/api/v1/skills/{skill_id}")
        resource = await client.get(
            f"/api/v1/skills/{skill_id}/resources/references/guide.md"
        )

    assert detail.status_code == 200
    assert "请优先读取" in detail.json()["instructions"]
    assert resource.status_code == 200
    assert resource.json()["content"] == "本地资源正文"


async def test_import_local_skill_rejects_missing_skill_md(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    package = tmp_path / "bad-skill"
    package.mkdir()

    async with api_client as client:
        response = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )

    assert response.status_code == 400
    assert response.json()["code"] == "skill_import_invalid_source"


async def test_import_local_skill_accepts_skill_md_file(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text(
        "---\n"
        "name: file-import\n"
        "description: 从单个 SKILL.md 导入\n"
        "---\n"
        "只包含说明正文。\n",
        encoding="utf-8",
    )

    async with api_client as client:
        response = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(skill_file), "enabled": True},
        )

    assert response.status_code == 201
    assert response.json()["name"] == "file-import"
    assert response.json()["resourceCount"] == 0


async def test_import_local_skill_accepts_document_style_package(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    package = tmp_path / "valuation-analysis-1.0.0"
    (package / "modules").mkdir(parents=True)
    (package / "references").mkdir()
    (package / "scripts").mkdir()
    body = "\n".join(f"第 {index} 行：分析框架说明。" for index in range(650))
    (package / "SKILL.md").write_text(
        "---\n"
        "name: 股票价值投资分析 (valuation-analysis)\n"
        "description: A股和港股价值投资分析系统。\n"
        "author: 弗兰克小斯基（Frankski）\n"
        "license: Copyright (c) 2026. All rights reserved.\n"
        "---\n"
        f"{body}\n",
        encoding="utf-8",
    )
    (package / "README.md").write_text("说明文档", encoding="utf-8")
    (package / "requirements.txt").write_text("akshare\n", encoding="utf-8")
    (package / ".DS_Store").write_bytes(b"ignored")
    (package / "modules" / "financial_analysis.md").write_text(
        "财务分析模块",
        encoding="utf-8",
    )
    (package / "references" / "usage_guide.md").write_text(
        "使用指南",
        encoding="utf-8",
    )
    (package / "scripts" / "dcf_calculator.py").write_text(
        "print('dcf')\n",
        encoding="utf-8",
    )

    async with api_client as client:
        imported = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )
        detail = await client.get(f"/api/v1/skills/{imported.json()['id']}")

    assert imported.status_code == 201
    body_json = imported.json()
    assert body_json["name"] == "股票价值投资分析 (valuation-analysis)"
    assert body_json["enabled"] is True
    assert body_json["validationStatus"] == "valid"
    assert body_json["metadata"]["author"] == "弗兰克小斯基（Frankski）"
    resources = {item["relativePath"] for item in detail.json()["resources"]}
    assert {
        "README.md",
        "requirements.txt",
        "modules/financial_analysis.md",
        "references/usage_guide.md",
        "scripts/dcf_calculator.py",
    } <= resources
    assert ".DS_Store" not in resources


async def test_import_url_skill_accepts_https_skill_md(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote = FakeRemoteSkillClient(
        [
            httpx.Response(
                200,
                content=(
                    "---\n"
                    "name: remote-md-skill\n"
                    "description: 从 HTTPS 下载的 Skill\n"
                    "---\n"
                    "remote instructions\n"
                ).encode(),
            )
        ]
    )
    monkeypatch.setattr(skills_module.socket, "getaddrinfo", public_getaddrinfo)
    monkeypatch.setattr(skills_module.httpx, "AsyncClient", lambda **_kwargs: remote)

    async with api_client as client:
        response = await client.post(
            "/api/v1/skills/import-url",
            json={"url": "https://example.test/SKILL.md?token=secret", "enabled": True},
        )

    assert response.status_code == 201
    assert response.json()["name"] == "remote-md-skill"
    assert response.json()["enabled"] is True
    assert remote.urls == ["https://example.test/SKILL.md?token=secret"]


async def test_import_url_skill_accepts_zip_and_rejects_private_target(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote = FakeRemoteSkillClient([httpx.Response(200, content=zip_skill_package())])
    monkeypatch.setattr(skills_module.socket, "getaddrinfo", public_getaddrinfo)
    monkeypatch.setattr(skills_module.httpx, "AsyncClient", lambda **_kwargs: remote)

    async with api_client as client:
        imported = await client.post(
            "/api/v1/skills/import-url",
            json={"url": "https://example.test/skill.zip", "enabled": True},
        )
        detail = await client.get(f"/api/v1/skills/{imported.json()['id']}")
        monkeypatch.setattr(
            skills_module.socket,
            "getaddrinfo",
            lambda *_args, **_kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
            ],
        )
        rejected = await client.post(
            "/api/v1/skills/import-url",
            json={"url": "https://localhost/skill.zip", "enabled": True},
        )

    assert imported.status_code == 201
    assert imported.json()["name"] == "remote-zip-skill"
    assert detail.json()["resources"][0]["relativePath"] == "references/guide.md"
    assert rejected.status_code == 403
    assert rejected.json()["code"] == "skill_remote_target_forbidden"


async def test_skill_openapi_is_global_and_old_routes_are_removed(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        document = (await client.get("/openapi.json")).json()
        old_list = await client.get("/api/v1/workspaces/ws-old/skills")
        old_import = await client.post(
            "/api/v1/workspaces/ws-old/skills/import", json={}
        )
    assert "/api/v1/skills" in document["paths"]
    assert "/api/v1/skills/import-local" in document["paths"]
    assert "/api/v1/skills/import-url" in document["paths"]
    assert "/api/v1/workspaces/{workspaceId}/skills" not in document["paths"]
    assert "/api/v1/workspaces/{workspaceId}/skills/import" not in document["paths"]
    skill_properties = document["components"]["schemas"]["SkillOut"]["properties"]
    assert "workspaceId" not in skill_properties
    assert "sourceWorkspaceId" not in skill_properties
    assert "SkillImportIn" not in document["components"]["schemas"]
    assert old_list.status_code == old_import.status_code == 404


async def test_validation_updates_without_revision_and_snapshot_is_global(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    enabled_id = await create_skill(service, "enabled")
    second_enabled_id = await create_skill(service, "second-enabled")
    disabled_id = await create_skill(service, "disabled")
    disabled = await service.get_skill(disabled_id)
    await service.update_skill(
        disabled_id,
        SkillUpdateIn(enabled=False, expectedRevision=disabled.revision),
    )
    before = await service.get_skill(enabled_id)
    registry_before_validate = local_store.read_json(EXTENSIONS_MANIFEST)[
        "registryRevision"
    ]
    validation = await service.validate_skill(enabled_id)
    after = await service.get_skill(enabled_id)
    assert validation.validation_status == "valid"
    assert after.revision == before.revision
    assert (
        local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
        == registry_before_validate
    )

    automatic = await service.build_snapshot(selected_skill_ids=[])
    assert automatic.schema_version == 2
    assert {item.id for item in automatic.skills} == {
        enabled_id,
        second_enabled_id,
    }
    explicit = await service.build_snapshot(selected_skill_ids=[enabled_id])
    assert {item.id for item in explicit.skills} == {
        enabled_id,
        second_enabled_id,
    }
    selected_flags = {item.id: item.explicitly_selected for item in explicit.skills}
    assert selected_flags == {enabled_id: True, second_enabled_id: False}
    assert automatic.registry_revision >= 1
    assert len(automatic.snapshot_sha256) == 64
    enabled_snapshot = next(item for item in automatic.skills if item.id == enabled_id)
    assert (
        Path(enabled_snapshot.base_path)
        == (local_store.data_dir / "extensions" / "skills" / enabled_id).resolve()
    )
    filtered = await service.build_snapshot(
        selected_skill_ids=[], disabled_skill_ids=[enabled_id]
    )
    assert [item.id for item in filtered.skills] == [second_enabled_id]
    with pytest.raises(ApiError) as disabled_error:
        await service.build_snapshot(
            selected_skill_ids=[enabled_id], disabled_skill_ids=[enabled_id]
        )
    assert disabled_error.value.code == "skill_disabled_for_conversation"
    with pytest.raises(ApiError) as missing_error:
        await service.build_snapshot(selected_skill_ids=["skill_missing"])
    assert missing_error.value.code == "skill_invalid"


async def test_legacy_skill_content_moves_to_application_extensions_directory(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "legacy-location")
    external = local_store.data_dir / "extensions" / "skills" / skill_id
    legacy = local_store.path(f"extensions/skills/content/{skill_id}")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(external), str(legacy))

    restarted = SkillService(LocalStore(local_store.data_dir))
    await restarted._store.initialize()
    await restarted.initialize()

    assert external.is_dir()
    assert not legacy.exists()
    snapshot = await restarted.build_snapshot(selected_skill_ids=[skill_id])
    assert Path(snapshot.skills[0].base_path) == external.resolve()


async def test_invalid_context_remains_editable_but_never_enters_snapshot(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    oversized = "x\n" * 1001
    skill_id = await create_skill(service, "too-long", oversized)
    created = await service.get_skill(skill_id)
    assert created.validation_status == "invalid"
    assert created.enabled is False
    assert (await service.build_snapshot(selected_skill_ids=[])).skills == []
    repaired = await service.update_skill(
        skill_id,
        SkillUpdateIn(
            instructions="已精简。",
            enabled=True,
            expectedRevision=created.revision,
        ),
    )
    assert repaired.validation_status == "valid"
    assert repaired.enabled is True


async def test_resource_symlink_hardlink_and_size_are_rejected(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "resource-safe")
    content = local_store.data_dir / "extensions" / "skills" / skill_id
    references = content / "references"
    references.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    (references / "link.txt").symlink_to(outside)
    with pytest.raises(ApiError) as symlink_error:
        await service.validate_skill(skill_id)
    assert symlink_error.value.code == "skill_invalid"
    (references / "link.txt").unlink()
    os.link(outside, references / "hard.txt")
    with pytest.raises(ApiError) as hardlink_error:
        await service.validate_skill(skill_id)
    assert hardlink_error.value.code == "skill_invalid"
    (references / "hard.txt").unlink()
    (references / "large.txt").write_bytes(b"x" * (RESOURCE_LIMIT + 1))
    with pytest.raises(ApiError) as size_error:
        await service.validate_skill(skill_id)
    assert size_error.value.code == "skill_package_too_large"


async def test_skill_event_replay_rebuilds_global_index(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "replay")
    events = local_store.read_jsonl(SKILLS_EVENTS)
    assert events
    async with local_store.transaction():
        local_store.write_json(SKILLS_INDEX, {"broken": True})
    restarted = SkillService(LocalStore(local_store.data_dir))
    await restarted._store.initialize()
    await restarted.initialize()
    detail = await restarted.get_skill(skill_id)
    assert detail.name == "replay"
    assert "workspaceId" not in json.dumps(
        restarted._store.read_json(SKILLS_INDEX), ensure_ascii=False
    )


async def test_snapshot_and_patch_share_consistency_lock(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "snapshot-race", "旧版本")
    current = await service.get_skill(skill_id)
    snapshot_read = asyncio.Event()
    release = asyncio.Event()

    async def pause() -> None:
        snapshot_read.set()
        await release.wait()

    monkeypatch.setattr(service, "_after_snapshot_index_read", pause)
    snapshot_task = asyncio.create_task(
        service.build_snapshot(selected_skill_ids=[skill_id])
    )
    await snapshot_read.wait()
    patch_task = asyncio.create_task(
        service.update_skill(
            skill_id,
            SkillUpdateIn(instructions="新版本", expectedRevision=current.revision),
        )
    )
    await asyncio.sleep(0)
    assert not patch_task.done()
    release.set()
    snapshot = await snapshot_task
    await patch_task
    assert snapshot.skills[0].instructions == "旧版本"
    latest = await service.build_snapshot(selected_skill_ids=[skill_id])
    assert latest.skills[0].instructions == "新版本"


def test_chat_schema_keeps_skill_ids_strict() -> None:
    request = ChatStreamIn.model_validate(
        {
            "conversationId": "conv-1",
            "messages": [{"role": "user", "content": "hello"}],
            "skillIds": ["skill-1"],
        }
    )
    assert request.skill_ids == ["skill-1"]
    with pytest.raises(Exception):
        ChatStreamIn.model_validate(
            {
                "messages": [{"role": "user", "content": "hello"}],
                "skillIds": [],
                "disabledSkillIds": [],
            }
        )


async def test_registry_revision_changes_with_desired_skill_state(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    before = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    skill_id = await create_skill(service, "revision")
    after_create = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    current = await service.get_skill(skill_id)
    await service.update_skill(
        skill_id,
        SkillUpdateIn(enabled=False, expectedRevision=current.revision),
    )
    after_update = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    assert after_create == before + 1
    assert after_update == after_create + 1
