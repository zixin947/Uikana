import io
from pathlib import Path

import pytest
from httpx import AsyncClient
from PIL import Image

from app.config import get_config
from app.services.kernel_vault import VaultPathFilter

_HOST = {"Authorization": "Bearer " + "fixture-vault-host"}


async def _attach(
    api: AsyncClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, dict[str, str]]:
    monkeypatch.setattr(get_config(), "vault_host_token", "fixture-vault-host")
    result = await api.post(
        "/internal/v1/vault/register", json={"rootPath": str(root)}, headers=_HOST
    )
    summary = result.raise_for_status().json()
    assert summary["allowAgentWrites"] is False
    assert str(root) not in result.text
    access = (
        (await api.post("/internal/v1/vault/access", headers=_HOST))
        .raise_for_status()
        .json()
    )
    return "/api/v1/vault/" + summary["vaultId"], {
        "Authorization": "Bearer " + access["token"]
    }


@pytest.mark.anyio
async def test_vault_keeps_markdown_and_handles_conflicting_file_edits(
    api_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "笔记"
    vault.mkdir()
    (vault / ".obsidian").mkdir()
    (vault / "参考.md").write_text("# 参考\n")
    (vault / ".hidden.md").write_text("hidden")
    (vault / "ignore.pdf").write_bytes(b"pdf")
    prefix, headers = await _attach(api_client, vault, monkeypatch)
    assert (await api_client.get("/api/v1/vault/config")).status_code == 401
    assert (
        await api_client.post(
            "/internal/v1/vault/register",
            headers=headers,
            json={"rootPath": str(tmp_path)},
        )
    ).status_code == 403
    (
        await api_client.post(
            prefix + "/directories", json={"path": "资料"}, headers=headers
        )
    ).raise_for_status()
    created = (
        (await api_client.post(prefix + "/notes", json={}, headers=headers))
        .raise_for_status()
        .json()
    )
    assert created["path"] == "Inbox/未命名.md"
    initial = "---\r\ntopic: 阅读\r\n---\r\n# 本轮\r\n\r\n[[参考]]\r\n"
    query = {"path": created["path"]}
    saved = (
        (
            await api_client.put(
                prefix + "/notes",
                params=query,
                headers=headers,
                json={"content": initial, "revision": created["revision"]},
            )
        )
        .raise_for_status()
        .json()
    )
    note = vault / created["path"]
    assert note.read_bytes() == initial.encode()
    link = await api_client.get(
        prefix + "/resolve-link",
        params={**query, "link": "参考#参考|别名"},
        headers=headers,
    )
    assert link.raise_for_status().json() == {"paths": ["参考.md"], "fragment": "参考"}
    note.write_text("Obsidian 更新")
    stale = await api_client.put(
        prefix + "/notes",
        params=query,
        headers=headers,
        json={"content": "编辑器中的旧稿", "revision": saved["revision"]},
    )
    assert stale.status_code == 409 and note.read_text() == "Obsidian 更新"
    current = (
        (await api_client.get(prefix + "/notes", params=query, headers=headers))
        .raise_for_status()
        .json()
    )
    renamed = (
        (
            await api_client.post(
                prefix + "/rename",
                headers=headers,
                json={**query, "name": "已整理", "revision": current["revision"]},
            )
        )
        .raise_for_status()
        .json()
    )
    assert (
        not note.exists() and (vault / renamed["path"]).read_text() == "Obsidian 更新"
    )
    (
        await api_client.delete(
            prefix + "/entries",
            params={"path": renamed["path"], "revision": renamed["revision"]},
            headers=headers,
        )
    ).raise_for_status()
    assert list((vault / ".trash").glob("*.md"))[0].read_text() == "Obsidian 更新"
    tree = (
        (await api_client.get(prefix + "/tree", headers=headers))
        .raise_for_status()
        .json()
    )
    assert {entry["name"] for entry in tree} == {"Inbox", "资料", "参考.md"}


@pytest.mark.anyio
async def test_vault_rejects_links_and_keeps_original_root_identity(
    api_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    original = outside / "private.md"
    original.write_text("fixture")
    (vault / "alias").symlink_to(outside, target_is_directory=True)
    (vault / "link.md").symlink_to(original)
    prefix, headers = await _attach(api_client, vault, monkeypatch)
    for path in ("../outside/private.md", "alias/private.md", "link.md", str(original)):
        response = await api_client.get(
            prefix + "/notes", params={"path": path}, headers=headers
        )
        assert 400 <= response.status_code < 500
        assert str(original) not in response.text
    response = await api_client.post(
        prefix + "/directories", json={"path": "alias/new"}, headers=headers
    )
    assert response.status_code == 409 and not (outside / "new").exists()
    assert (await api_client.get(prefix + "/tree", headers=headers)).json() == []
    vault.rename(tmp_path / "original-root")
    vault.mkdir()
    assert (await api_client.get(prefix + "/tree", headers=headers)).status_code == 409


@pytest.mark.anyio
async def test_vault_image_and_settings_use_renderer_scope(
    api_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / "照片.md"
    note.write_text("# 照片")
    prefix, headers = await _attach(api_client, vault, monkeypatch)
    image = io.BytesIO()
    Image.new("RGB", (5, 7), color=(125, 75, 60)).save(image, "PNG")
    parameters = {"path": note.name}
    uploaded = (
        (
            await api_client.post(
                prefix + "/media",
                params=parameters,
                headers=headers,
                content=image.getvalue(),
            )
        )
        .raise_for_status()
        .json()["path"]
    )
    result = await api_client.get(
        prefix + "/media", params={**parameters, "source": uploaded}, headers=headers
    )
    assert result.content == image.getvalue() == (vault / uploaded).read_bytes()
    assert result.headers["content-type"] == "image/png"
    bad = await api_client.post(
        prefix + "/media", params=parameters, headers=headers, content=b"<svg/>"
    )
    assert bad.status_code == 415
    settings = (
        (await api_client.get("/api/v1/vault/config", headers=headers))
        .raise_for_status()
        .json()
    )
    settings.pop("isObsidianVault")
    settings.update(allowAgentWrites=True, enabled=False)
    result = (
        (await api_client.put("/api/v1/vault/config", headers=headers, json=settings))
        .raise_for_status()
        .json()
    )
    assert result["allowAgentWrites"] is True and result["enabled"] is False
    assert (await api_client.get(prefix + "/tree", headers=headers)).status_code == 409


def test_vault_filters_root_split_across_stream_chunks(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    path_filter = VaultPathFilter(root)
    assert path_filter.feed("message", "已读 " + str(root)[:-3]) == "已读 "
    assert path_filter.feed("message", str(root)[-3:] + "/笔记.md") == "Vault/笔记.md"
    assert path_filter.feed("thinking", "使用 /") == "使用 "
    assert path_filter.finish("thinking") == "/"
