from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def test_attachment_snapshot_get_delete(
    api_client: AsyncClient, tmp_path: Path, local_store: LocalStore
) -> None:
    source = tmp_path / "note.txt"
    source.write_text("附件正文", encoding="utf-8")
    async with api_client as client:
        created = await client.post(
            "/api/v1/attachments",
            json={
                "path": str(source),
                "name": "note.txt",
                "size": source.stat().st_size,
            },
        )
        source.unlink()
        detail = await client.get(f"/api/v1/attachments/{created.json()['id']}")
        deleted = await client.delete(f"/api/v1/attachments/{created.json()['id']}")
        missing = await client.get(f"/api/v1/attachments/{created.json()['id']}")

    assert created.status_code == 200
    assert detail.json()["content"] == "附件正文"
    assert detail.json()["mimeType"] == "text/plain"
    assert deleted.json() == {"ok": True}
    assert missing.status_code == 404
    index_text = local_store.path("attachments/index.json").read_text()
    assert str(source) not in index_text


async def test_attachment_errors(api_client: AsyncClient, tmp_path: Path) -> None:
    unsupported = tmp_path / "bad.bin"
    unsupported.write_bytes(b"abc")
    async with api_client as client:
        wrong_type = await client.post(
            "/api/v1/attachments",
            json={"path": str(unsupported), "name": "bad.bin", "size": 3},
        )
        missing = await client.get(f"/api/v1/attachments/{uuid4()}")
    assert wrong_type.status_code == 400
    assert wrong_type.json()["code"] == "unsupported_attachment_type"
    assert missing.status_code == 404


async def test_attachment_content_path_rejects_invalid_id(
    local_store: LocalStore,
) -> None:
    try:
        local_store.attachment_content_path("../../outside")
    except ValueError:
        pass
    else:
        raise AssertionError("非法附件 ID 必须被拒绝")
